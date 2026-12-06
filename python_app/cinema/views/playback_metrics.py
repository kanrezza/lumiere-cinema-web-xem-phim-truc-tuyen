"""Accept idempotent player events for the watch page that issued the token."""

from uuid import UUID, uuid4

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from ..access import require_watch
from ..models import Episode, PlaybackSession

SALT = 'lumiere.playback-metrics'
EVENT_FIELDS = {
    'start': {'started': True},
    'finish': {'started': True, 'finished': True},
    'error': {'failed': True},
    'stall': {'started': True, 'stalled': True},
}


def visitor_key(request):
    return salted_hmac(SALT, f'{request.user.pk}:{request.session.session_key}').hexdigest()


def issue_metrics_token(request, episode):
    return signing.dumps([uuid4().hex, episode.pk, visitor_key(request)], salt=SALT)


@login_required
@require_POST
@never_cache
def playback_metrics(request, pk):
    updates = EVENT_FIELDS.get(request.POST.get('event'))
    token = request.POST.get('token', '')
    if updates is None or not token or len(token) > 512:
        return HttpResponse(status=400)
    try:
        playback_id, episode_id, visitor = signing.loads(token, salt=SALT, max_age=12 * 60 * 60)
        playback_id = UUID(playback_id)
    except (signing.BadSignature, TypeError, ValueError, AttributeError):
        return HttpResponse(status=400)
    if episode_id != pk or visitor != visitor_key(request):
        return HttpResponse(status=403)

    episode = get_object_or_404(Episode.objects.select_related('movie'), pk=pk)
    require_watch(request.user, episode)
    session, created = PlaybackSession.objects.get_or_create(
        pk=playback_id, episode=episode, defaults=updates,
    )
    if not created and any(not getattr(session, field) for field in updates):
        PlaybackSession.objects.filter(pk=session.pk).update(**updates)
    return HttpResponse(status=204)
