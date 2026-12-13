from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class SubscriptionPlan(models.Model):
    creator = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='subscription_plan',
    )
    monthly_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(1)],
    )
    currency = models.CharField(max_length=3, choices=(('INR', 'INR'),), default='INR')
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(monthly_price__gte=1),
                name='subscription_plan_price_min',
            ),
        ]

    def __str__(self):
        return f'{self.creator} plan'


class Subscription(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        EXPIRED = 'expired', 'Expired'

    subscriber = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='subscriptions',
    )
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='creator_subscriptions',
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    starts_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    cancel_at_period_end = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-starts_at', '-id')
        constraints = [
            models.UniqueConstraint(
                fields=('subscriber', 'creator'),
                condition=Q(status='active'),
                name='unique_active_creator_subscription',
            ),
            models.CheckConstraint(
                condition=~Q(subscriber=models.F('creator')),
                name='subscription_not_self',
            ),
        ]
        indexes = [
            models.Index(
                fields=('subscriber', 'status', 'expires_at'),
                name='sub_subscriber_status_exp',
            ),
            models.Index(
                fields=('creator', 'status', 'expires_at'),
                name='sub_creator_status_exp',
            ),
        ]

    def __str__(self):
        return f'{self.subscriber} -> {self.creator} ({self.status})'


class Payment(models.Model):
    class Status(models.TextChoices):
        CREATED = 'created', 'Created'
        CAPTURED = 'captured', 'Captured'
        FAILED = 'failed', 'Failed'

    subscriber = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='subscription_payments',
    )
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='creator_payments',
    )
    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payments',
    )
    order_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    razorpay_payment_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CREATED)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-created_at', '-id')
        indexes = [
            models.Index(fields=('subscriber', 'created_at'), name='payment_user_created'),
            models.Index(fields=('creator', 'created_at'), name='payment_creator_created'),
        ]

    def __str__(self):
        return f'{self.order_id or "unsubmitted order"} ({self.status})'


class WebhookEvent(models.Model):
    event_id = models.CharField(max_length=100, unique=True)
    event_type = models.CharField(max_length=100)
    order_id = models.CharField(max_length=100, blank=True)
    razorpay_payment_id = models.CharField(max_length=100, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=('event_type', 'received_at'), name='webhook_type_received'),
        ]

    def __str__(self):
        return f'{self.event_type}: {self.event_id}'
