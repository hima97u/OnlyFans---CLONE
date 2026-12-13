import mimetypes

from django.db.models import Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from subscriptions.models import Subscription

from .models import Post
from .permissions import can_view_post
from .serializers import PostSerializer


def protected_media_response(request, post):
    if post.deleted_at or post.suspended_at or not post.published_at:
        return Response({'detail': 'This post is unavailable.'}, status=status.HTTP_404_NOT_FOUND)
    if not can_view_post(post, request.user):
        raise PermissionDenied('An active subscription or follow is required to view this post.')
    if not post.media:
        return Response({'detail': 'This post has no media.'}, status=status.HTTP_404_NOT_FOUND)
    content_type = mimetypes.guess_type(post.media.name)[0] or 'application/octet-stream'
    try:
        response = FileResponse(post.media.open('rb'), content_type=content_type)
    except FileNotFoundError:
        return Response({'detail': 'Post media was not found.'}, status=status.HTTP_404_NOT_FOUND)
    response['Cache-Control'] = 'private, no-store'
    response['Vary'] = 'Authorization'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


class PostCreateView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = PostSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        post = serializer.save(author=request.user)
        return Response(
            PostSerializer(post, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class PostListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        now = timezone.now()
        follower_posts = Q(
            author__follower_relationships__follower=request.user,
            visibility=Post.FOLLOWERS,
        )
        subscribed_posts = Q(
            author__creator_subscriptions__subscriber=request.user,
            author__creator_subscriptions__status=Subscription.Status.ACTIVE,
            author__creator_subscriptions__expires_at__gt=now,
            visibility=Post.SUBSCRIBER,
        )
        posts = Post.objects.filter(
            Q(author=request.user) | Q(author__is_active=True),
            deleted_at__isnull=True,
            suspended_at__isnull=True,
            published_at__isnull=False,
        ).filter(
            Q(author=request.user)
            | Q(visibility=Post.FREE)
            | follower_posts
            | subscribed_posts,
        ).select_related('author', 'author__profile').distinct()[:50]
        return Response(PostSerializer(posts, many=True, context={'request': request}).data)


class PostMediaView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, post_id):
        post = get_object_or_404(Post.objects.select_related('author'), pk=post_id)
        return protected_media_response(request, post)


class PostMediaFileView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, media_path):
        post = get_object_or_404(
            Post.objects.select_related('author'),
            media=f'posts/{media_path}',
        )
        return protected_media_response(request, post)
