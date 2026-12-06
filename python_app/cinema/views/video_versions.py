"""Studio upload, preview and activation of a private playback version."""

from urllib.parse import urlencode
from uuid import UUID

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.defaultfilters import filesizeformat
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from ..models import Episode, VideoVersion
from ..video_inventory import asset_sizes
from ..video_processing_progress import read_video_progress
from ..video_quality import LEGACY_SEGMENT, RENDITION_PLAYLIST, RENDITION_SEGMENT, master_playlist, media_segments
from ..video_versions import (
    VersionError, activate_version, asset_directory, queue_version, read_renditions, require_file, source_bytes,
)
from .playback import _media_manifest


def _require_change(user):
    if not (user.is_active and user.is_staff and user.has_perm('cinema.change_episode')):
        raise PermissionDenied


def _uuid(value):
    try:
        return UUID(value)
    except (TypeError, ValueError, AttributeError):
        return None


def _preview_url(pk, version_id, filename):
    return reverse('admin:video_version_stream', args=[pk, version_id, filename])


def _version_url(pk, **params):
    base = reverse('admin:video_versions', args=[pk])
    return base + ('?' + urlencode(params) if params else '')


def _post(request, episode):
    pk = episode.pk
    expected = _uuid(request.POST.get('current'))
    action = request.POST.get('action')
    try:
        if getattr(request, '_video_upload_error', None):
            raise VersionError(request._video_upload_error)
        if expected != episode.asset_id:
            raise VersionError(_('Bản đang phát đã thay đổi. Hãy tải lại trang.'))
        if action == 'activate':
            activate_version(pk, expected, _uuid(request.POST.get('target')))
            messages.success(request, _('Đã đổi bản đang phát. Các bản trước vẫn có thể khôi phục.'))
        elif action in ('compact', 'upload'):
            upload = None
            mode = VideoVersion.Mode.COMPACT
            if action == 'upload':
                field = forms.FileField(validators=Episode._meta.get_field('source').validators)
                upload = field.clean(request.FILES.get('source'))
                mode = VideoVersion.Mode.REPLACEMENT
            queue_version(pk, expected, mode, upload)
            messages.success(request, _('Đã đưa bản thử vào hàng đợi xử lý.'))
        else:
            raise VersionError(_('Thao tác video không hợp lệ.'))
    except forms.ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    except VersionError as exc:
        messages.error(request, str(exc))
    except OSError:
        messages.error(request, _('Không thể đọc hoặc ghi file trong kho video. Kiểm tra file và dung lượng ổ đĩa.'))
    return redirect(_version_url(pk))


def _preview_asset(episode, version_id):
    if version_id and version_id == episode.asset_id and episode.status == 'ready':
        return episode.asset_id
    if version_id and episode.video_versions.filter(id=version_id, status=VideoVersion.Status.READY).exists():
        return version_id
    raise Http404


def _status(version):
    stage = version.get_status_display()
    percent = None
    if version.status == VideoVersion.Status.PROCESSING:
        progress = read_video_progress(version.pk)
        if progress and not progress['stale']:
            percent = progress['percent']
            stage = {
                'probing': _('Đang kiểm tra video gốc'),
                'encoding': _('Đang tạo bản phát'),
                'finalizing': _('Đang hoàn tất bản phát'),
            }[progress['stage']]
    return {'id': str(version.pk), 'state': version.status, 'stage': stage, 'percent': percent}


def _comparison(episode, selected):
    current, current_incomplete = asset_sizes(episode.asset_id)
    candidate, candidate_incomplete = asset_sizes(selected.pk) if selected is not None else ([], False)
    current_sizes, candidate_sizes = dict(current), dict(candidate)
    tiers = sorted(set(current_sizes) | set(candidate_sizes), key=lambda value: value or 0)
    rows = [{
        'label': f'{quality}p' if quality else _('Bản phát HLS'),
        'current': current_sizes.get(quality),
        'candidate': candidate_sizes.get(quality),
    } for quality in tiers]
    if current or candidate:
        rows.append({
            'label': _('Tổng bản phát HLS'),
            'current': sum(current_sizes.values()) if current and not current_incomplete else None,
            'candidate': sum(candidate_sizes.values()) if candidate and not candidate_incomplete else None,
        })
    rows.append({
        'label': _('File video gốc'),
        'current': source_bytes(episode.source.name),
        'candidate': source_bytes(selected.source_name) if selected else None,
    })
    for row in rows:
        for column in ('current', 'candidate'):
            size = row[column]
            row[column] = filesizeformat(size) if size is not None else '—'
    return rows, current_incomplete or candidate_incomplete


@require_http_methods(['GET', 'HEAD', 'POST'])
def versions(request, pk, site):
    _require_change(request.user)
    episode = get_object_or_404(Episode.objects.select_related('movie'), pk=pk)
    if request.method == 'POST':
        return _post(request, episode)
    jobs = episode.video_versions.exclude(pk=episode.asset_id)
    if request.GET.get('status') == '1':
        page = Paginator(jobs, 12).get_page(request.GET.get('page'))
        return JsonResponse({'versions': [_status(version) for version in page]})

    has_live_asset = episode.status == 'ready'
    preview_id = request.GET.get('preview')
    ready = jobs.filter(status=VideoVersion.Status.READY)
    selected = ready.filter(pk=_uuid(preview_id)).first() if preview_id else None
    preview_asset = _preview_asset(episode, _uuid(preview_id)) if preview_id else None
    compare = selected or ready.first()
    comparison, incomplete = _comparison(episode, compare)
    preview_url = None
    preview_choices = []
    if preview_asset:
        try:
            renditions = read_renditions(asset_directory(preview_asset))
        except (OSError, ValueError, PermissionDenied):
            renditions = []
        if renditions:
            preview_url = _preview_url(pk, preview_asset, 'index.m3u8')
            preview_choices = [{
                'label': rendition.label,
                'url': _preview_url(pk, preview_asset, rendition.playlist),
            } for rendition in renditions]

    page = Paginator(jobs, 12).get_page(request.GET.get('page'))
    rows = []
    can_prepare = has_live_asset and not jobs.filter(base_asset_id=episode.asset_id, status__in=(
        VideoVersion.Status.PENDING, VideoVersion.Status.PROCESSING,
    )).exists()
    for version in page:
        restorable = version.activated_at is not None
        is_ready = version.status == VideoVersion.Status.READY
        rows.append({
            'version': version,
            'status': _status(version),
            'preview_url': _version_url(pk, preview=version.pk, page=page.number) + '#video-preview' if is_ready else '',
            'can_activate': has_live_asset and is_ready and (restorable or version.base_asset_id == episode.asset_id),
            'restorable': restorable, 'error': _(version.error) if version.error else '',
        })
    context = {
        **site.each_context(request),
        'title': _('Phiên bản video'), 'episode': episode,
        'comparison': comparison, 'compare': compare, 'incomplete': incomplete,
        'preview_requested': bool(preview_id), 'preview_url': preview_url,
        'preview_is_current': preview_asset == episode.asset_id,
        'preview_choices': preview_choices, 'can_prepare': can_prepare,
        'has_live_asset': has_live_asset,
        'has_source': source_bytes(episode.source.name) is not None,
        'rows': rows, 'page': page,
        'status_url': _version_url(pk, status=1, page=page.number),
        'reload_url': _version_url(pk, page=page.number),
        'current_preview_url': _version_url(pk, preview=episode.asset_id, page=page.number) + '#video-preview',
        'prev_url': _version_url(pk, page=page.previous_page_number()) if page.has_previous() else '',
        'next_url': _version_url(pk, page=page.next_page_number()) if page.has_next() else '',
    }
    request.current_app = site.name
    return TemplateResponse(request, 'studio/video_versions.html', context)


@require_safe
def preview_stream(request, pk, version_id, filename):
    _require_change(request.user)
    if filename != 'index.m3u8' and not any(pattern.fullmatch(filename) for pattern in (
        RENDITION_PLAYLIST, RENDITION_SEGMENT, LEGACY_SEGMENT,
    )):
        raise Http404
    episode = get_object_or_404(Episode, pk=pk)
    directory = asset_directory(_preview_asset(episode, version_id))

    def url_for(name):
        return _preview_url(pk, version_id, name)

    try:
        renditions = read_renditions(directory)
        if filename == 'index.m3u8' and renditions[0].playlist != 'index.m3u8':
            return HttpResponse(master_playlist(renditions, url_for), content_type='application/vnd.apple.mpegurl')
        rendition = next((entry for entry in renditions if entry.playlist == filename or entry.owns_segment(filename)), None)
        if rendition is None:
            raise Http404
        playlist = require_file(directory / rendition.playlist, 2 * 1024**2)
        if filename == rendition.playlist:
            return HttpResponse(_media_manifest(playlist, rendition, url_for), content_type='application/vnd.apple.mpegurl')
        _, segments = media_segments(playlist, rendition)
        if not any(segment[0] == filename for segment in segments):
            raise Http404
        return FileResponse(require_file(directory / filename).open('rb'), content_type='video/mp2t')
    except (OSError, ValueError, PermissionDenied):
        raise Http404 from None
