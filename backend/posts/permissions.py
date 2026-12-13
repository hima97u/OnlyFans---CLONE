from django.utils import timezone

from follows.models import Follow
from subscriptions.models import Subscription


def can_view_post(post, user):
    if post.author_id == user.id or post.visibility == post.FREE:
        return True
    if post.visibility == post.FOLLOWERS:
        return Follow.objects.filter(follower=user, following_id=post.author_id).exists()
    if post.visibility == post.SUBSCRIBER:
        return Subscription.objects.filter(
            subscriber=user,
            creator_id=post.author_id,
            status=Subscription.Status.ACTIVE,
            expires_at__gt=timezone.now(),
        ).exists()
    return False
