import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from posts.models import Post
from posts.permissions import can_view_post

from .models import Payment, Subscription, SubscriptionPlan, WebhookEvent
from .views import expire_due_subscriptions


class SubscriptionApiTests(APITestCase):
    def setUp(self):
        user_model = get_user_model()
        self.subscriber = user_model.objects.create_user(
            username='subscriber',
            email='subscriber@example.com',
            password='Pass12345!',
        )
        self.creator = user_model.objects.create_user(
            username='creator',
            email='creator@example.com',
            password='Pass12345!',
        )
        self.plan = SubscriptionPlan.objects.create(
            creator=self.creator,
            monthly_price=Decimal('125.00'),
        )
        self.client.force_authenticate(self.subscriber)

    def make_payment(self):
        return Payment.objects.create(
            subscriber=self.subscriber,
            creator=self.creator,
            order_id='order_test_1',
            amount=self.plan.monthly_price,
            currency='INR',
        )

    def test_creator_plan_can_be_updated_and_read_publicly(self):
        self.client.force_authenticate(self.creator)
        response = self.client.post(
            '/api/subscriptions/plans/',
            {'monthly_price': '199.00', 'currency': 'INR', 'enabled': True},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['monthly_price'], '199.00')

        self.client.force_authenticate(user=None)
        response = self.client.get(f'/api/creators/{self.creator.pk}/plan/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['plan']['monthly_price'], '199.00')

    @override_settings(RAZORPAY_KEY_ID='rzp_test_id', RAZORPAY_KEY_SECRET='rzp_test_secret')
    @patch('subscriptions.views.create_order')
    def test_checkout_uses_creator_plan_price_and_prevents_self_subscription(self, create_order):
        create_order.return_value = {'id': 'order_test_1', 'amount': 12500}
        response = self.client.post(
            '/api/subscriptions/checkout/',
            {'creator_id': self.creator.pk},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['amount'], 12500)
        self.assertEqual(Payment.objects.get().amount, Decimal('125.00'))

        self.plan.creator = self.subscriber
        self.plan.save()
        response = self.client.post(
            '/api/subscriptions/checkout/',
            {'creator_id': self.subscriber.pk},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(RAZORPAY_KEY_ID='rzp_test_id', RAZORPAY_KEY_SECRET='rzp_test_secret')
    @patch('subscriptions.views.create_order')
    def test_checkout_rejects_an_existing_active_subscription(self, create_order):
        now = timezone.now()
        Subscription.objects.create(
            subscriber=self.subscriber,
            creator=self.creator,
            starts_at=now,
            expires_at=now + timedelta(days=30),
        )
        response = self.client.post(
            '/api/subscriptions/checkout/',
            {'creator_id': self.creator.pk},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        create_order.assert_not_called()

    @override_settings(RAZORPAY_KEY_ID='rzp_test_id', RAZORPAY_KEY_SECRET='rzp_test_secret')
    @patch('subscriptions.views.create_order')
    def test_expired_subscription_can_be_renewed_with_a_new_order(self, create_order):
        now = timezone.now()
        subscription = Subscription.objects.create(
            subscriber=self.subscriber,
            creator=self.creator,
            status=Subscription.Status.EXPIRED,
            starts_at=now - timedelta(days=31),
            expires_at=now - timedelta(days=1),
        )
        create_order.return_value = {'id': 'order_renewal', 'amount': 12500}
        response = self.client.post(f'/api/subscriptions/{subscription.pk}/renew/')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['order_id'], 'order_renewal')
        create_order.assert_called_once()

    @override_settings(RAZORPAY_KEY_ID='rzp_test_id', RAZORPAY_KEY_SECRET='rzp_test_secret')
    @patch('subscriptions.views.fetch_payment')
    def test_verified_captured_payment_activates_subscription(self, fetch_payment_mock):
        payment = self.make_payment()
        payment_id = 'pay_test_1'
        signature = hmac.new(
            b'rzp_test_secret',
            f'{payment.order_id}|{payment_id}'.encode(),
            hashlib.sha256,
        ).hexdigest()
        fetch_payment_mock.return_value = {
            'id': payment_id,
            'order_id': payment.order_id,
            'amount': 12500,
            'currency': 'INR',
            'status': 'captured',
        }

        response = self.client.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': payment.order_id,
                'razorpay_payment_id': payment_id,
                'razorpay_signature': signature,
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.CAPTURED)
        self.assertEqual(payment.subscription.expires_at - payment.subscription.starts_at, timedelta(days=30))
        fetch_payment_mock.assert_called_once_with(payment_id)

    @override_settings(RAZORPAY_KEY_ID='rzp_test_id', RAZORPAY_KEY_SECRET='rzp_test_secret')
    @patch('subscriptions.views.capture_payment')
    @patch('subscriptions.views.fetch_payment')
    def test_authorized_payment_is_captured_server_side_before_activation(
        self,
        fetch_payment_mock,
        capture_payment_mock,
    ):
        payment = self.make_payment()
        payment_id = 'pay_test_authorized'
        signature = hmac.new(
            b'rzp_test_secret',
            f'{payment.order_id}|{payment_id}'.encode(),
            hashlib.sha256,
        ).hexdigest()
        fetch_payment_mock.side_effect = [
            {
                'id': payment_id,
                'order_id': payment.order_id,
                'amount': 12500,
                'currency': 'INR',
                'status': 'authorized',
            },
            {
                'id': payment_id,
                'order_id': payment.order_id,
                'amount': 12500,
                'currency': 'INR',
                'status': 'captured',
            },
        ]

        response = self.client.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': payment.order_id,
                'razorpay_payment_id': payment_id,
                'razorpay_signature': signature,
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        capture_payment_mock.assert_called_once_with(payment_id, 12500, 'INR')
        self.assertEqual(Payment.objects.get().status, Payment.Status.CAPTURED)

    @override_settings(RAZORPAY_KEY_ID='rzp_test_id', RAZORPAY_KEY_SECRET='rzp_test_secret')
    @patch('subscriptions.views.fetch_payment')
    def test_invalid_checkout_signature_does_not_activate_subscription(self, fetch_payment_mock):
        payment = self.make_payment()
        response = self.client.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': payment.order_id,
                'razorpay_payment_id': 'pay_forged',
                'razorpay_signature': 'not-a-valid-signature',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(Payment.objects.get().status, Payment.Status.CREATED)
        fetch_payment_mock.assert_not_called()

    @override_settings(RAZORPAY_WEBHOOK_SECRET='webhook_test_secret')
    def test_captured_webhook_is_verified_and_idempotent(self):
        payment = self.make_payment()
        payload = json.dumps({
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_webhook_1',
                        'order_id': payment.order_id,
                        'amount': 12500,
                        'currency': 'INR',
                        'status': 'captured',
                    },
                },
            },
        }).encode()
        signature = hmac.new(b'webhook_test_secret', payload, hashlib.sha256).hexdigest()

        def send_webhook():
            return self.client.generic(
                'POST',
                '/api/webhooks/razorpay/',
                payload,
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE=signature,
                HTTP_X_RAZORPAY_EVENT_ID='evt_test_1',
            )

        first_response = send_webhook()
        second_response = send_webhook()
        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.data['status'], 'duplicate')
        self.assertEqual(Subscription.objects.count(), 1)
        self.assertEqual(WebhookEvent.objects.filter(processed_at__isnull=False).count(), 1)

    @override_settings(RAZORPAY_WEBHOOK_SECRET='webhook_test_secret')
    def test_invalid_webhook_signature_cannot_activate_a_subscription(self):
        payment = self.make_payment()
        payload = json.dumps({
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_forged',
                        'order_id': payment.order_id,
                        'amount': 12500,
                        'currency': 'INR',
                        'status': 'captured',
                    },
                },
            },
        }).encode()
        response = self.client.generic(
            'POST',
            '/api/webhooks/razorpay/',
            payload,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE='invalid',
            HTTP_X_RAZORPAY_EVENT_ID='evt_forged',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Subscription.objects.exists())
        self.assertFalse(WebhookEvent.objects.exists())

    def test_cancel_keeps_access_until_expiry_then_expires(self):
        now = timezone.now()
        subscription = Subscription.objects.create(
            subscriber=self.subscriber,
            creator=self.creator,
            starts_at=now,
            expires_at=now + timedelta(days=30),
        )
        post = Post.objects.create(author=self.creator, body='Members only', visibility=Post.SUBSCRIBER)

        response = self.client.post(f'/api/subscriptions/{subscription.pk}/cancel/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['cancel_at_period_end'])
        self.assertTrue(can_view_post(post, self.subscriber))

        Subscription.objects.filter(pk=subscription.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        expire_due_subscriptions(subscriber=self.subscriber)
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, Subscription.Status.EXPIRED)
        self.assertFalse(can_view_post(post, self.subscriber))

    def test_subscriber_only_posts_and_media_are_denied_without_active_subscription(self):
        post = Post.objects.create(
            author=self.creator,
            body='Private post',
            visibility=Post.SUBSCRIBER,
        )

        response = self.client.get('/api/posts/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(any(item['id'] == post.pk for item in response.data))
        self.assertEqual(
            self.client.get(f'/api/posts/{post.pk}/media/').status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(f'/api/posts/{post.pk}/comments/').status_code,
            status.HTTP_403_FORBIDDEN,
        )
        post.media = 'posts/private.jpg'
        post.save(update_fields=('media',))
        self.assertEqual(
            self.client.get('/media/posts/private.jpg').status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_active_subscriber_can_stream_protected_post_media(self):
        now = timezone.now()
        with TemporaryDirectory(prefix='subscription-media-') as media_root:
            with self.settings(MEDIA_ROOT=media_root):
                post = Post.objects.create(
                    author=self.creator,
                    body='Private post',
                    visibility=Post.SUBSCRIBER,
                )
                post.media.save(
                    'secret.txt',
                    SimpleUploadedFile('secret.txt', b'paid content'),
                    save=True,
                )
                Subscription.objects.create(
                    subscriber=self.subscriber,
                    creator=self.creator,
                    starts_at=now,
                    expires_at=now + timedelta(days=30),
                )
                response = self.client.get(f'/api/posts/{post.pk}/media/')
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(b''.join(response.streaming_content), b'paid content')
                response.close()
