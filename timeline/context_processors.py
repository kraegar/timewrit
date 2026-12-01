from django.conf import settings


def auth_settings(request):
    """
    Exposes architecture-level auth flags and pending moderation counts
    to all templates.
    """
    pending_comments_count = 0
    user = getattr(request, 'user', None)
    if user and user.is_authenticated and user.is_staff:
        from .models import PublicComment
        qs = PublicComment.objects.filter(status='pending')
        if not user.is_superuser:
            qs = qs.filter(target_owner=user)
        pending_comments_count = qs.count()

    return {
        'USE_IAP': getattr(settings, 'USE_IAP', False),
        'USE_GOOGLE_OAUTH': getattr(settings, 'USE_GOOGLE_OAUTH', False),
        'PENDING_COMMENTS_COUNT': pending_comments_count,
    }
