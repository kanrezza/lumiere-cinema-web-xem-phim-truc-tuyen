"""Studio labels are presentation-only; model metadata stays unchanged."""
from django import template
from django.urls import reverse
from django.utils.translation import gettext

from cinema.studio import MODEL_LABELS, build_navigation

register = template.Library()


@register.simple_tag(takes_context=True)
def studio_menu(context):
    request = context.get('request')
    user = getattr(request, 'user', context.get('user'))
    return build_navigation(user, getattr(request, 'path', ''))


@register.inclusion_tag('studio/video_tabs.html', takes_context=True)
def studio_video_tabs(context):
    """One tab bar for every page of the video workspace."""
    from cinema.views.studio_video import pending_intro_count

    request = context['request']
    current = getattr(request.resolver_match, 'url_name', '')
    pages = [('video_center', gettext('Hàng đợi'))]
    if request.user.has_perm('cinema.change_episode'):
        pages.append(('video_batch_intake', gettext('Nhập theo mùa')))
    pages += [
        ('video_storage', gettext('Kho video')),
        ('intro_suggestions', gettext('Mốc mở đầu')),
        ('playback_stats', gettext('Thống kê')),
    ]
    intro_count = pending_intro_count()
    return {'tabs': [{
        'url': reverse(f'admin:{name}'), 'label': label, 'current': name == current,
        'count': intro_count if name == 'intro_suggestions' else 0,
    } for name, label in pages]}


@register.filter
def studio_model_label(value, form='plural'):
    model = getattr(value, 'model_name', str(value)).lower()
    labels = MODEL_LABELS.get(model)
    if labels:
        return gettext(labels[0] if form == 'singular' else labels[1])
    return getattr(value, 'verbose_name_plural', value)


@register.simple_tag(takes_context=True)
def studio_page_title(context):
    request = context.get('request')
    path = getattr(request, 'path', '')
    if path.rstrip('/') == '/admin/login':
        return gettext('Đăng nhập quản trị')
    if context.get('studio_dashboard') or path.rstrip('/') in ('/admin', '/studio'):
        return gettext('Tổng quan hệ thống')
    opts = context.get('opts')
    if opts is not None:
        singular = studio_model_label(opts, 'singular')
        if context.get('add'):
            return gettext('Thêm %(value)s') % {'value': singular}
        if context.get('change'):
            return gettext('Chỉnh sửa %(value)s') % {'value': singular}
        if context.get('cl') is not None:
            return studio_model_label(opts)
    return context.get('title') or 'Lumière Studio'
