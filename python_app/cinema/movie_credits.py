"""Shared, role-aware people credits for film details and playback."""


from django.utils.translation import gettext
def credit_groups(movie):
    groups = []
    directors = list(movie.directors.all())
    actors = list(movie.actors.all())
    if directors:
        groups.append({'title': gettext('Đạo diễn'), 'route': 'director', 'people': directors})
    if actors:
        groups.append({
            'title': gettext('Diễn viên lồng tiếng') if movie.original_voice_cast else gettext('Diễn viên'),
            'note': gettext('Bản gốc') if movie.original_voice_cast else '',
            'route': 'actor',
            'people': actors,
        })
    return groups
