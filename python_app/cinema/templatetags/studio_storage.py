from django import template

from ..storage_alert import disk_alert

register = template.Library()


@register.inclusion_tag('studio/storage_alert.html', takes_context=True)
def storage_alert(context):
    request = context.get('request')
    user = getattr(request, 'user', None)
    if user is None or not user.has_perm('cinema.view_episode'):
        return {'alert': None}
    return {'alert': disk_alert(), 'can_open_storage': True}
