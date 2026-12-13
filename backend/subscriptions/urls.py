from django.urls import path

from .views import (
    CheckoutView,
    MySubscriptionsView,
    SubscriptionCancelView,
    SubscriptionPlanView,
    SubscriptionRenewView,
)

urlpatterns = [
    path('plans/', SubscriptionPlanView.as_view(), name='subscription-plan'),
    path('checkout/', CheckoutView.as_view(), name='subscription-checkout'),
    path('me/', MySubscriptionsView.as_view(), name='my-subscriptions'),
    path('<int:subscription_id>/cancel/', SubscriptionCancelView.as_view(), name='subscription-cancel'),
    path('<int:subscription_id>/renew/', SubscriptionRenewView.as_view(), name='subscription-renew'),
]
