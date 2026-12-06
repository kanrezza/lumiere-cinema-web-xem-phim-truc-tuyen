"""Studio interface for previewing a folder and uploading one reviewed episode at a time."""

import json

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.template.response import TemplateResponse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from ..models import Episode, Movie
from ..series import season_for
from ..subtitles import normalize_subtitle
from ..validation import positive_id
from ..video_batch import LANGUAGE_LABELS, MAX_FILES, load_review, queue_reviewed_file, review_batch


def _manifest_id(value):
    return positive_id(value) if type(value) in (int, str) else None


def _plan(request):
    try:
        data = json.loads(request.body)
    except (UnicodeDecodeError, ValueError) as error:
        raise ValidationError(_('Danh sách tệp không hợp lệ.')) from error
    if not isinstance(data, dict):
        raise ValidationError(_('Danh sách tệp không hợp lệ.'))
    movie = Movie.objects.filter(pk=_manifest_id(data.get('movie')), kind='series').first()
    if movie is None:
        raise ValidationError(_('Chọn một phim bộ trong danh mục.'))
    raw_season = data.get('season')
    season = _manifest_id(raw_season)
    if raw_season not in (None, '') and (season is None or season > 9999):
        raise ValidationError(_('Số mùa cần nằm trong khoảng 1–9999.'))
    language = data.get('language', '')
    if not isinstance(language, str) or (language and language not in LANGUAGE_LABELS):
        raise ValidationError(_('Chọn ngôn ngữ phụ đề hợp lệ.'))
    if language and not request.user.has_perm('cinema.add_subtitle'):
        raise PermissionDenied
    return review_batch(request.user, movie, data.get('files'), season, language)


def _confirmed_upload(request):
    files = request.FILES
    upload_issue = getattr(request, '_video_upload_error', '') or getattr(request, '_subtitle_upload_error', '')
    if upload_issue:
        raise ValidationError(upload_issue)
    review = load_review(request.user, request.POST.get('review', ''))
    source = forms.FileField(validators=Episode._meta.get_field('source').validators).clean(files.get('source'))
    subtitle = files.get('batch_subtitle')
    if [source.name, source.size] != review['source']:
        raise ValidationError(_('Video tải lên khác với tệp đã đối chiếu.'))
    if subtitle is not None and not request.user.has_perm('cinema.add_subtitle'):
        raise PermissionDenied
    if (None if subtitle is None else [subtitle.name, subtitle.size]) != review['subtitle']:
        raise ValidationError(_('Phụ đề tải lên khác với tệp đã đối chiếu.'))
    content = normalize_subtitle(subtitle) if subtitle is not None else None
    episode = queue_reviewed_file(review, source, content)
    return {'episode': episode.pk, 'message': _('Đã đưa video vào hàng đợi xử lý.')}


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def batch_intake(request, site):
    if not (request.user.is_active and request.user.is_staff and request.user.has_perm('cinema.change_episode')):
        raise PermissionDenied
    if request.method == 'POST':
        try:
            action = request.GET.get('action')
            if action == 'review' and request.content_type == 'application/json':
                return JsonResponse(_plan(request))
            if action == 'queue' and request.content_type == 'multipart/form-data':
                return JsonResponse(_confirmed_upload(request))
            raise ValidationError(_('Thao tác video không hợp lệ.'))
        except ValidationError as error:
            return JsonResponse({'message': ' '.join(error.messages)}, status=422)
        except OSError:
            return JsonResponse({
                'message': _('Không thể đọc hoặc ghi file trong kho video. Kiểm tra file và dung lượng ổ đĩa.'),
            }, status=503)

    movie_options = []
    selected = positive_id(request.GET.get('movie'))
    movies = Movie.objects.filter(kind='series', episodes__isnull=False).distinct().order_by('title', 'pk')
    for movie in movies:
        parsed = season_for(movie)
        movie_options.append({
            'movie': movie, 'season': parsed.number if parsed else None, 'selected': movie.pk == selected,
        })
    request.current_app = site.name
    return TemplateResponse(request, 'studio/video_batch_intake.html', {
        **site.each_context(request),
        'title': _('Nhập video theo mùa'),
        'movie_options': movie_options,
        'can_add_subtitle': request.user.has_perm('cinema.add_subtitle'),
        'max_files': MAX_FILES,
    })
