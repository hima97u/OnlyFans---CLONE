import json
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Payment, Subscription, SubscriptionPlan, WebhookEvent
from .serializers import (
    CheckoutRequestSerializer,
    CreatorBriefSerializer,
    CreatorSubscriberSerializer,
    PaymentHistorySerializer,
    PaymentVerificationSerializer,
    SubscriptionPlanSerializer,
    SubscriptionSerializer,
)
from .services import (
    PaymentProviderError,
    capture_payment,
    create_order,
    fetch_payment,
    verify_checkout_signature,
    verify_webhook_signature,
)


SUBSCRIPTION_DAYS = 30
User = get_user_model()


def expire_due_subscriptions(subscriber=None, creator=None):
    queryset = Subscription.objects.filter(
        status=Subscription.Status.ACTIVE,
        expires_at__lte=timezone.now(),
    )
    if subscriber is not None:
        queryset = queryset.filter(subscriber=subscriber)
    if creator is not None:
        queryset = queryset.filter(creator=creator)
    queryset.update(status=Subscription.Status.EXPIRED, updated_at=timezone.now())


def create_checkout_order(subscriber, creator_id):
    creator = User.objects.filter(pk=creator_id, is_active=True).first()
    if creator is None:
        raise NotFound('This creator is unavailable.')
    if creator.pk == subscriber.pk:
        raise ValidationError({'creator_id': 'You cannot subscribe to yourself.'})

    plan = SubscriptionPlan.objects.filter(creator=creator, enabled=True).first()
    if plan is None:
        raise NotFound('This creator does not have an active subscription plan.')

    now = timezone.now()
    expire_due_subscriptions(subscriber=subscriber, creator=creator)
    if Subscription.objects.filter(
        subscriber=subscriber,
        creator=creator,
        status=Subscription.Status.ACTIVE,
        expires_at__gt=now,
    ).exists():
        raise ValidationError({'detail': 'You already have an active subscription to this creator.'})

    pending_payment = Payment.objects.filter(
        subscriber=subscriber,
        creator=creator,
        status=Payment.Status.CREATED,
        order_id__isnull=False,
    ).order_by('-created_at').first()
    if pending_payment is not None:
        return pending_payment, {
            'id': pending_payment.order_id,
            'amount': int(pending_payment.amount * Decimal('100')),
        }

    payment = Payment.objects.create(
        subscriber=subscriber,
        creator=creator,
        amount=plan.monthly_price,
        currency=plan.currency,
    )
    try:
        order = create_order(payment, f'sub_{payment.pk}')
    except PaymentProviderError:
        Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.FAILED)
        raise

    payment.order_id = order['id']
    payment.save(update_fields=('order_id', 'updated_at'))
    return payment, order


def _validate_captured_payment(payment, provider_payment):
    if provider_payment.get('order_id') != payment.order_id:
        raise ValidationError({'detail': 'Payment does not match the Razorpay order.'})
    expected_amount = int(payment.amount * Decimal('100'))
    if provider_payment.get('amount') != expected_amount:
        raise ValidationError({'detail': 'Payment amount does not match the subscription plan.'})
    if provider_payment.get('currency') != payment.currency:
        raise ValidationError({'detail': 'Payment currency does not match the subscription plan.'})
    if provider_payment.get('status') != 'captured':
        raise ValidationError({'detail': 'Razorpay has not captured this payment yet.'})
    payment_id = provider_payment.get('id')
    if not isinstance(payment_id, str) or not payment_id:
        raise ValidationError({'detail': 'Razorpay returned an invalid payment ID.'})
    return payment_id


def record_captured_payment(payment_id, provider_payment):
    try:
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(pk=payment_id)
            if payment.status == Payment.Status.CAPTURED and payment.subscription_id:
                return payment

            razorpay_payment_id = _validate_captured_payment(payment, provider_payment)
            duplicate = Payment.objects.filter(
                razorpay_payment_id=razorpay_payment_id,
            ).exclude(pk=payment.pk).exists()
            if duplicate:
                raise ValidationError({'detail': 'This Razorpay payment was already processed.'})

            now = timezone.now()
            expire_due_subscriptions(subscriber=payment.subscriber, creator=payment.creator)
            subscription = Subscription.objects.filter(
                subscriber=payment.subscriber,
                creator=payment.creator,
                status=Subscription.Status.ACTIVE,
                expires_at__gt=now,
            ).first()
            if subscription is None:
                subscription = Subscription.objects.create(
                    subscriber=payment.subscriber,
                    creator=payment.creator,
                    status=Subscription.Status.ACTIVE,
                    starts_at=now,
                    expires_at=now + timedelta(days=SUBSCRIPTION_DAYS),
                )
            else:
                subscription.expires_at = max(subscription.expires_at, now) + timedelta(days=SUBSCRIPTION_DAYS)
                subscription.cancel_at_period_end = False
                subscription.cancelled_at = None
                subscription.save(update_fields=(
                    'expires_at', 'cancel_at_period_end', 'cancelled_at', 'updated_at',
                ))

            payment.razorpay_payment_id = razorpay_payment_id
            payment.status = Payment.Status.CAPTURED
            payment.verified_at = now
            payment.subscription = subscription
            payment.save(update_fields=(
                'razorpay_payment_id', 'status', 'verified_at', 'subscription', 'updated_at',
            ))
            return payment
    except IntegrityError:
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(pk=payment_id)
            if payment.status == Payment.Status.CAPTURED and payment.subscription_id:
                return payment
            razorpay_payment_id = _validate_captured_payment(payment, provider_payment)
            if Payment.objects.filter(
                razorpay_payment_id=razorpay_payment_id,
            ).exclude(pk=payment.pk).exists():
                raise ValidationError({'detail': 'This Razorpay payment was already processed.'})
            now = timezone.now()
            subscription = Subscription.objects.select_for_update().filter(
                subscriber=payment.subscriber,
                creator=payment.creator,
                status=Subscription.Status.ACTIVE,
                expires_at__gt=now,
            ).first()
            if subscription is None:
                raise ValidationError({'detail': 'Unable to activate this captured payment.'})
            subscription.expires_at = max(subscription.expires_at, now) + timedelta(days=SUBSCRIPTION_DAYS)
            subscription.cancel_at_period_end = False
            subscription.cancelled_at = None
            subscription.save(update_fields=(
                'expires_at', 'cancel_at_period_end', 'cancelled_at', 'updated_at',
            ))
            payment.razorpay_payment_id = razorpay_payment_id
            payment.status = Payment.Status.CAPTURED
            payment.verified_at = now
            payment.subscription = subscription
            payment.save(update_fields=(
                'razorpay_payment_id', 'status', 'verified_at', 'subscription', 'updated_at',
            ))
            return payment


class SubscriptionPlanView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        plan = SubscriptionPlan.objects.filter(creator=request.user).first()
        return Response({
            'plan': SubscriptionPlanSerializer(plan).data if plan else None,
        })

    def post(self, request):
        serializer = SubscriptionPlanSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan, created = SubscriptionPlan.objects.update_or_create(
            creator=request.user,
            defaults=serializer.validated_data,
        )
        return Response(
            SubscriptionPlanSerializer(plan).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class CreatorPlanView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, creator_id):
        creator = get_object_or_404(User, pk=creator_id, is_active=True)
        plan = SubscriptionPlan.objects.filter(creator=creator, enabled=True).first()
        return Response({
            'creator': CreatorBriefSerializer(creator).data,
            'plan': SubscriptionPlanSerializer(plan).data if plan else None,
        })


class CheckoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = CheckoutRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payment, _ = create_checkout_order(
                request.user,
                serializer.validated_data['creator_id'],
            )
        except PaymentProviderError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(self._checkout_response(payment), status=status.HTTP_201_CREATED)

    @staticmethod
    def _checkout_response(payment):
        return {
            'key_id': settings.RAZORPAY_KEY_ID,
            'order_id': payment.order_id,
            'amount': int(payment.amount * Decimal('100')),
            'currency': payment.currency,
            'payment_record_id': payment.pk,
            'creator': CreatorBriefSerializer(payment.creator).data,
        }


class SubscriptionRenewView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, subscription_id):
        subscription = get_object_or_404(
            Subscription.objects.select_related('creator'),
            pk=subscription_id,
            subscriber=request.user,
        )
        now = timezone.now()
        if subscription.status == Subscription.Status.ACTIVE and subscription.expires_at > now:
            raise ValidationError({'detail': 'This subscription is still active.'})
        if subscription.status != Subscription.Status.EXPIRED:
            subscription.status = Subscription.Status.EXPIRED
            subscription.save(update_fields=('status', 'updated_at'))

        try:
            payment, _ = create_checkout_order(request.user, subscription.creator_id)
        except PaymentProviderError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(CheckoutView._checkout_response(payment), status=status.HTTP_201_CREATED)


class SubscriptionCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, subscription_id):
        subscription = get_object_or_404(
            Subscription,
            pk=subscription_id,
            subscriber=request.user,
        )
        if subscription.status == Subscription.Status.ACTIVE and subscription.expires_at <= timezone.now():
            subscription.status = Subscription.Status.EXPIRED
            subscription.save(update_fields=('status', 'updated_at'))
        if subscription.status != Subscription.Status.ACTIVE:
            raise ValidationError({'detail': 'This subscription is no longer active.'})
        if not subscription.cancel_at_period_end:
            subscription.cancel_at_period_end = True
            subscription.cancelled_at = timezone.now()
            subscription.save(update_fields=('cancel_at_period_end', 'cancelled_at', 'updated_at'))
        return Response(SubscriptionSerializer(subscription).data)


class MySubscriptionsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        expire_due_subscriptions(subscriber=request.user)
        subscriptions = Subscription.objects.filter(
            subscriber=request.user,
        ).select_related('creator', 'creator__profile')
        payments = Payment.objects.filter(
            subscriber=request.user,
        ).select_related('creator', 'creator__profile')
        return Response({
            'subscriptions': SubscriptionSerializer(subscriptions, many=True).data,
            'payments': PaymentHistorySerializer(payments, many=True).data,
        })


class CreatorSubscribersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, creator_id):
        if request.user.pk != creator_id:
            return Response({'detail': 'You can only view your own subscribers.'}, status=status.HTTP_403_FORBIDDEN)
        expire_due_subscriptions(creator=request.user)
        subscriptions = Subscription.objects.filter(
            creator=request.user,
        ).select_related('subscriber', 'subscriber__profile')
        active_count = subscriptions.filter(
            status=Subscription.Status.ACTIVE,
            expires_at__gt=timezone.now(),
        ).count()
        return Response({
            'active_count': active_count,
            'subscribers': CreatorSubscriberSerializer(subscriptions, many=True).data,
        })


class PaymentVerificationView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = PaymentVerificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payment = get_object_or_404(
            Payment,
            order_id=data['razorpay_order_id'],
            subscriber=request.user,
        )
        if payment.status == Payment.Status.CAPTURED and payment.subscription_id:
            return Response({
                'payment': PaymentHistorySerializer(payment).data,
                'subscription': SubscriptionSerializer(payment.subscription).data,
            })

        try:
            signature_valid = verify_checkout_signature(
                data['razorpay_order_id'],
                data['razorpay_payment_id'],
                data['razorpay_signature'],
            )
            if not signature_valid:
                return Response({'detail': 'Invalid Razorpay payment signature.'}, status=status.HTTP_400_BAD_REQUEST)
            provider_payment = fetch_payment(data['razorpay_payment_id'])
            if provider_payment.get('status') == 'authorized':
                capture_payment(
                    data['razorpay_payment_id'],
                    int(payment.amount * Decimal('100')),
                    payment.currency,
                )
                provider_payment = fetch_payment(data['razorpay_payment_id'])
        except PaymentProviderError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        try:
            payment = record_captured_payment(payment.pk, provider_payment)
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'payment': PaymentHistorySerializer(payment).data,
            'subscription': SubscriptionSerializer(payment.subscription).data,
        })


class RazorpayWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        body = request.body
        signature = request.headers.get('X-Razorpay-Signature', '')
        if not verify_webhook_signature(body, signature):
            return Response({'detail': 'Invalid Razorpay webhook signature.'}, status=status.HTTP_400_BAD_REQUEST)
        event_id = request.headers.get('X-Razorpay-Event-Id', '').strip()
        if not event_id:
            return Response({'detail': 'Razorpay event ID is required.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return Response({'detail': 'Invalid webhook JSON.'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(payload, dict) or not isinstance(payload.get('payload'), dict):
            return Response({'detail': 'Invalid webhook payload.'}, status=status.HTTP_400_BAD_REQUEST)

        event_type = payload.get('event', '')
        payment_payload = payload['payload'].get('payment')
        entity = payment_payload.get('entity') if isinstance(payment_payload, dict) else None
        if not isinstance(event_type, str) or not isinstance(entity, dict):
            return Response({'detail': 'Invalid webhook event.'}, status=status.HTTP_400_BAD_REQUEST)
        order_id = entity.get('order_id', '')
        payment_id = entity.get('id', '')
        if len(event_id) > 100:
            return Response({'detail': 'Invalid Razorpay event ID.'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            event, created = WebhookEvent.objects.get_or_create(
                event_id=event_id,
                defaults={
                    'event_type': event_type,
                    'order_id': order_id,
                    'razorpay_payment_id': payment_id,
                },
            )
            if not created and event.processed_at:
                return Response({'status': 'duplicate'})

            if event_type == 'payment.captured':
                payment = Payment.objects.select_for_update().filter(order_id=order_id).first()
                if payment is None:
                    return Response({'detail': 'Unknown Razorpay order.'}, status=status.HTTP_404_NOT_FOUND)
                try:
                    record_captured_payment(payment.pk, entity)
                except ValidationError as exc:
                    return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
            elif event_type == 'payment.failed':
                Payment.objects.filter(
                    order_id=order_id,
                    status=Payment.Status.CREATED,
                ).update(status=Payment.Status.FAILED)

            event.event_type = event_type
            event.order_id = order_id
            event.razorpay_payment_id = payment_id
            event.processed_at = timezone.now()
            event.save(update_fields=(
                'event_type', 'order_id', 'razorpay_payment_id', 'processed_at',
            ))
        return Response({'status': 'processed'})
