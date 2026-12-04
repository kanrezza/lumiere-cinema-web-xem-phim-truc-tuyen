"""Shared, role-aware people credits for film details and playback."""


def credit_groups(movie):
    groups = []
    directors = list(movie.directors.all())
    actors = list(movie.actors.all())
    if directors:
        groups.append({'title': 'Đạo diễn', 'route': 'director', 'people': directors})
    if actors:
        groups.append({
            'title': 'Diễn viên lồng tiếng' if movie.original_voice_cast else 'Diễn viên',
            'note': 'Bản gốc' if movie.original_voice_cast else '',
            'route': 'actor',
            'people': actors,
        })
    return groups
