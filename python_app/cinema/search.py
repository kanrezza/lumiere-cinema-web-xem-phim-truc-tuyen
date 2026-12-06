"""Stored, database-side Vietnamese search without SQLite collation assumptions.

Names and titles have ordinary indexes for exact/prefix queries. Substring search,
especially descriptions, still needs a database scan; this is not a full-text
index. Normalized values are maintained by model.save(), including update_fields.
Raw SQL, QuerySet.update(), bulk_create() and bulk_update() bypass save(): callers
changing search sources through those APIs must also supply normalized values.
"""

import re
import unicodedata

from django.db.models import Case, IntegerField, Q, Value, When


WORD_SEPARATORS = r'[\W_]+'
FRANCHISE_NAMES = (
    ('tom and jerry', 'tom va jerry', 'tom n jerry', 'tom jerry'),
    ('phineas and ferb', 'phineas va ferb', 'phineas n ferb', 'phineas ferb'),
    ('courage the cowardly dog', 'chu cho nhut nhat'),
)


def normalize_search(value):
    """Casefold, remove Vietnamese diacritics and normalize whitespace."""
    value = unicodedata.normalize('NFKD', str(value or '')).casefold().replace('đ', 'd')
    return ' '.join(''.join(character for character in value if not unicodedata.combining(character)).split())


def filter_movie_search(queryset, query):
    """Keep the caller's publication/access scope and search related performers."""
    query = normalize_search(query)
    if not query:
        return queryset
    return queryset.filter(
        Q(search_title__contains=query)
        | Q(search_description__contains=query)
        | Q(actors__search_name__contains=query)
    ).distinct()


def filter_actor_search(queryset, query):
    query = normalize_search(query)
    return queryset.filter(search_name__contains=query) if query else queryset


def _title_phrases(query):
    words = re.sub(WORD_SEPARATORS, ' ', query).strip()
    for names in FRANCHISE_NAMES:
        for name in names:
            if re.search(rf'\b{re.escape(name)}\b', words):
                return tuple(words.replace(name, alias) for alias in names)
    return (words,) if words else ()


def _title_pattern(phrases):
    return '(' + '|'.join(WORD_SEPARATORS.join(map(re.escape, phrase.split())) for phrase in phrases) + ')'


def _typo_patterns(phrase):
    """Allow one mistyped letter in an otherwise complete title phrase."""
    words = [re.escape(word) for word in phrase.split()]
    for word_index, word in enumerate(phrase.split()):
        if len(word) < 4 or not word.isalpha():
            continue
        variants = set()
        letter = r'[^\W\d_]'
        for index, character in enumerate(word):
            before = re.escape(word[:index])
            after = re.escape(word[index + 1:])
            variants.update((before + after, before + letter + after, before + letter + re.escape(word[index:])))
            if index + 1 < len(word):
                variants.add(before + re.escape(word[index + 1] + character + word[index + 2:]))
        variants.add(re.escape(word) + letter)
        yield WORD_SEPARATORS.join([*words[:word_index], '(' + '|'.join(sorted(variants)) + ')', *words[word_index + 1:]])


def ranked_movie_search(queryset, query, ready):
    """Rank title matches before credits/synopses. Preserve the caller's scope."""
    normalized = normalize_search(query)
    if not normalized:
        return queryset
    phrases = _title_phrases(normalized)
    if not phrases:
        return queryset.none()

    pattern = _title_pattern(phrases)
    original = r'(^|[\W_])ten goc:\s*'
    original_words = original + r'(.*[\W_])?'
    end_title = r'(\s+\([0-9]{4}\))?[\W_]*$'
    exact_title = Q(search_title__regex=r'^[\W_]*' + pattern + r'[\W_]*$')
    exact_alternate = Q(search_description__regex=original + pattern + end_title) | Q(slug__regex='^' + pattern + '$')
    title_prefix = Q(search_title__regex=r'^[\W_]*' + pattern) | Q(search_description__regex=original + pattern)
    title_match = Q(search_title__regex=pattern) | Q(slug__regex=pattern) | Q(search_description__regex=original_words + pattern)

    people = Q(pk__in=queryset.model.actors.through.objects.filter(actor__search_name__contains=normalized).values('movie_id'))
    people |= Q(pk__in=queryset.model.directors.through.objects.filter(director__search_name__contains=normalized).values('movie_id'))
    synopsis = Q(search_description__contains=normalized)
    criteria = exact_alternate | title_prefix | title_match | people | synopsis
    ready_first = Case(When(ready, then=Value(0)), default=Value(1), output_field=IntegerField())
    ranked = queryset.filter(criteria).alias(
        search_rank=Case(
            When(exact_title, then=Value(0)),
            When(exact_alternate, then=Value(1)),
            When(title_prefix, then=Value(2)),
            When(title_match, then=Value(3)),
            When(people, then=Value(4)),
            default=Value(5),
            output_field=IntegerField(),
        ),
    ).order_by('search_rank', ready_first, '-created_at', '-pk')

    # Typos are useful when literal matches fail. Keep short queries literal
    # and bound the size of generated patterns for the header's live requests.
    if not 4 <= len(phrases[0]) <= 40 or ranked.exists():
        return ranked
    alternatives = [pattern for phrase in phrases for pattern in _typo_patterns(phrase)]
    if not alternatives:
        return ranked
    fuzzy = '(' + '|'.join(alternatives) + r')($|[\W_])'
    entire_word = r'(^|[\W_])' + fuzzy
    return queryset.filter(
        Q(search_title__regex=entire_word) | Q(slug__regex=entire_word) | Q(search_description__regex=original_words + fuzzy),
    ).order_by(ready_first, '-created_at', '-pk')
