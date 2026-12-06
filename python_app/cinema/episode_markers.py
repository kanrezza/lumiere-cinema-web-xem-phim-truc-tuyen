"""Validate the timestamps for skipping parts of an episode."""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


def validate_episode_markers(episode):
    start = episode.intro_start_seconds
    end = episode.intro_end_seconds
    credits = episode.credits_start_seconds
    errors = {}

    if (start is None) != (end is None):
        missing_field = 'intro_start_seconds' if start is None else 'intro_end_seconds'
        errors[missing_field] = _('Nhập cả mốc bắt đầu và kết thúc phần mở đầu.')
    elif isinstance(start, int) and isinstance(end, int) and end <= start:
        errors['intro_end_seconds'] = _('Mốc kết thúc mở đầu phải sau mốc bắt đầu.')

    if isinstance(credits, int):
        if credits <= 0:
            errors['credits_start_seconds'] = _('Danh đề phải bắt đầu sau giây 0.')
        elif isinstance(end, int) and credits < end:
            errors['credits_start_seconds'] = _('Danh đề phải bắt đầu sau phần mở đầu.')
    if isinstance(episode.duration, (int, float)) and episode.duration > 0:
        for field in ('intro_start_seconds', 'intro_end_seconds', 'credits_start_seconds'):
            position = getattr(episode, field)
            if isinstance(position, int) and position >= episode.duration:
                errors[field] = _('Mốc bỏ qua phải nằm trước cuối video.')

    if errors:
        raise ValidationError(errors)
