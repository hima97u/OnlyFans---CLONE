"""
URL configuration for OnlyFans project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from posts.views import PostMediaFileView
from subscriptions.views import (
    CreatorPlanView,
    CreatorSubscribersView,
    PaymentVerificationView,
    RazorpayWebhookView,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('accounts.urls')),
    path('api/follows/', include('follows.urls')),
    path('api/notifications/', include('notifications.urls')),
    path('api/posts/', include('posts.urls')),
    path('api/subscriptions/', include('subscriptions.urls')),
    path('api/creators/<int:creator_id>/plan/', CreatorPlanView.as_view(), name='creator-subscription-plan'),
    path('api/creators/<int:creator_id>/subscribers/', CreatorSubscribersView.as_view(), name='creator-subscribers'),
    path('api/payments/verify/', PaymentVerificationView.as_view(), name='payment-verification'),
    path('api/webhooks/razorpay/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    path('media/posts/<path:media_path>', PostMediaFileView.as_view(), name='protected-post-media-file'),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
