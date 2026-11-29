"""One effective screening clock for public history and Studio filters."""
from django.db.models import BigIntegerField, Case, DateTimeField, DurationField, ExpressionWrapper, F, Q, When
from django.db.models.functions import Cast, Coalesce, Least, Round

from .models import Premiere


def with_screening_clock(queryset):
    # SQLite and MySQL store DurationField values as integer microseconds.
    # Floating microseconds cannot be added to SQLite datetimes by Django.
    seconds = ExpressionWrapper(
        Cast(Round(F('episode__duration') * 1000000), output_field=BigIntegerField()),
        output_field=DurationField(),
    )
    return queryset.alias(clock_start=Coalesce('started_at', 'scheduled_at')).alias(
        natural_end=ExpressionWrapper(F('clock_start') + seconds, output_field=DateTimeField()),
    ).alias(clock_end=Case(
        When(status__in=(Premiere.Status.ENDED, Premiere.Status.CANCELLED),
             then=Least('natural_end', Coalesce('ended_at', 'natural_end'))),
        default=F('natural_end'), output_field=DateTimeField(),
    ))


def screening_scope(rows, view, now):
    running_status = Q(status__in=(Premiere.Status.SCHEDULED, Premiere.Status.LIVE))
    if view in ('ended', 'history'):
        return rows.filter(Q(status=Premiere.Status.ENDED) | (running_status & Q(clock_end__lte=now)))
    if view == 'cancelled':
        return rows.filter(status=Premiere.Status.CANCELLED)
    if view == 'active':
        return rows.filter(running_status, clock_end__gt=now)
    if view == 'live':
        return rows.filter(running_status, clock_start__lte=now, clock_end__gt=now)
    if view == 'scheduled':
        return rows.filter(running_status, clock_start__gt=now)
    return rows.none()
