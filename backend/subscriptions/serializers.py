import re

from rest_framework import serializers

from .models import Payment, Subscription, SubscriptionPlan


class SubscriptionPlanSerializer(serializers.ModelSerializer):
    creator_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = SubscriptionPlan
        fields = ('creator_id', 'monthly_price', 'currency', 'enabled', 'created_at', 'updated_at')
        read_only_fields = ('creator_id', 'created_at', 'updated_at')


class CheckoutRequestSerializer(serializers.Serializer):
    creator_id = serializers.IntegerField(min_value=1)


class PaymentVerificationSerializer(serializers.Serializer):
    razorpay_order_id = serializers.CharField(max_length=100)
    razorpay_payment_id = serializers.CharField(max_length=100)
    razorpay_signature = serializers.CharField(max_length=256)

    def validate_razorpay_payment_id(self, value):
        if not re.fullmatch(r'[A-Za-z0-9_]{1,100}', value):
            raise serializers.ValidationError('Invalid Razorpay payment ID.')
        return value


class CreatorBriefSerializer(serializers.Serializer):
    id = serializers.IntegerField(source='pk')
    username = serializers.CharField()
    display_name = serializers.SerializerMethodField()

    def get_display_name(self, user):
        profile = getattr(user, 'profile', None)
        return profile.display_name if profile and profile.display_name else user.username


class SubscriptionSerializer(serializers.ModelSerializer):
    creator = CreatorBriefSerializer(read_only=True)

    class Meta:
        model = Subscription
        fields = (
            'id', 'creator', 'status', 'starts_at', 'expires_at',
            'cancel_at_period_end', 'cancelled_at', 'created_at',
        )
        read_only_fields = fields


class PaymentHistorySerializer(serializers.ModelSerializer):
    creator = CreatorBriefSerializer(read_only=True)

    class Meta:
        model = Payment
        fields = ('id', 'creator', 'amount', 'currency', 'status', 'created_at', 'verified_at')
        read_only_fields = fields


class CreatorSubscriberSerializer(serializers.ModelSerializer):
    subscriber_id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(source='subscriber.username', read_only=True)
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = Subscription
        fields = (
            'id', 'subscriber_id', 'username', 'display_name', 'status',
            'starts_at', 'expires_at', 'cancel_at_period_end', 'cancelled_at',
        )
        read_only_fields = fields

    def get_display_name(self, subscription):
        profile = getattr(subscription.subscriber, 'profile', None)
        return profile.display_name if profile and profile.display_name else subscription.subscriber.username
