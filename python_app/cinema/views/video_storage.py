"""Studio summary and explicit confirmation for video cleanup."""

from uuid import UUID

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from ..studio import can_view
from ..video_storage import reclaim_version, storage_overview
from ..video_versions import VersionError


_CONFIRM_SALT = 'studio-video-cleanup'


def _cleanup_request(request):
    if request.POST.get('confirm') != 'yes':
        messages.error(request, _('Hãy xác nhận trước khi dọn bản video.'))
        return
    try:
        draft = signing.loads(request.POST.get('plan', ''), salt=_CONFIRM_SALT, max_age=3600)
        if draft['user'] != request.user.pk:
            raise PermissionDenied
        version = UUID(draft['version'])
        current = UUID(draft['current'])
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        messages.error(request, _('Xác nhận đã hết hạn. Hãy kiểm tra lại bản video.'))
        return
    try:
        reclaim_version(version, current, include_original=draft['original'])
    except VersionError as error:
        messages.error(request, str(error))
    except OSError:
        messages.error(request, _('Chưa dọn xong bản video. Hãy kiểm tra ổ đĩa rồi thử lại.'))
    else:
        messages.success(request, _('Đã dọn bản video đã chọn.'))


@require_http_methods(['GET', 'HEAD', 'POST'])
def video_storage(request, site):
    if not can_view(request.user, 'episode'):
        raise PermissionDenied
    can_change = request.user.has_perm('cinema.change_episode')
    can_reclaim = can_change and request.user.has_perm('cinema.delete_videoversion')
    if request.method == 'POST':
        if not can_reclaim:
            raise PermissionDenied
        _cleanup_request(request)
        return redirect('admin:video_storage')

    overview = storage_overview()
    summary = [
        (_('Tổng dung lượng video'), overview.total_bytes),
        (_('File video gốc'), overview.original_bytes),
        (_('HLS của các tập hiện tại'), overview.current_bytes),
        (_('HLS bản thử và bản trước'), overview.inactive_bytes),
        (_('HLS chưa gắn với tập hoặc phiên bản'), overview.untracked_bytes),
        (_('Dung lượng có thể dọn'), overview.reclaimable_bytes),
    ]
    page = Paginator(overview.rows, 25).get_page(request.GET.get('page'))
    review = plan = None
    if can_reclaim and request.GET.get('review'):
        review = next((row for row in overview.rows if
                       str(row.version.pk) == request.GET['review'] and row.reclaimable), None)
        if review:
            plan = signing.dumps({
                'user': request.user.pk,
                'version': str(review.version.pk),
                'current': str(review.version.episode.asset_id),
                'original': review.original_bytes is not None,
            }, salt=_CONFIRM_SALT)
        else:
            messages.warning(request, _('Bản video này hiện chưa thể dọn.'))
    request.current_app = site.name
    return TemplateResponse(request, 'studio/video_storage.html', {
        **site.each_context(request),
        'title': _('Kho video'),
        'summary': summary,
        'incomplete': overview.incomplete,
        'page': page,
        'can_change': can_change,
        'can_reclaim': can_reclaim,
        'review': review,
        'plan': plan,
    })
