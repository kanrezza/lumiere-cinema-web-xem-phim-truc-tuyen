"""Viewer watchlists, film comments and ratings."""

from django.utils.translation import gettext
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from ..models import Comment, Movie, Rating, Watchlist


@login_required
@require_POST
def watchlist_toggle(request, pk):
    movie = get_object_or_404(Movie, pk=pk, published=True)
    desired = request.POST.get('saved')
    if desired is None:
        item, saved = Watchlist.objects.get_or_create(user=request.user, movie=movie)
        if not saved:
            item.delete()
    elif desired in ('1', 'true'):
        Watchlist.objects.get_or_create(user=request.user, movie=movie)
        saved = True
    elif desired in ('0', 'false'):
        Watchlist.objects.filter(user=request.user, movie=movie).delete()
        saved = False
    else:
        return JsonResponse({'error': gettext('Trạng thái yêu thích không hợp lệ.')}, status=400)
    if 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({'saved': saved}, headers={'Cache-Control': 'private, no-store'})
    return redirect('movie', slug=movie.slug)


@login_required
@require_POST
def comment(request, pk):
    movie = get_object_or_404(Movie, pk=pk, published=True)
    content = request.POST.get('content', '').strip()
    if 1 <= len(content) <= 1000:
        submitted = Comment.objects.create(user=request.user, movie=movie, content=content)
        if submitted.moderation_status == Comment.Status.PENDING:
            messages.info(request, gettext('Bình luận đã được gửi và đang chờ duyệt.'))
    return redirect(reverse('movie', args=[movie.slug]) + '#discussion')


@login_required
@require_POST
def rate(request, pk):
    movie = get_object_or_404(Movie, pk=pk, published=True)
    try: score = int(request.POST.get('score', 0))
    except ValueError: score = 0
    if not 1 <= score <= 5:
        if 'application/json' in request.headers.get('Accept', ''):
            return JsonResponse({'error': gettext('Chọn điểm từ 1 đến 5 sao.')}, status=400)
        return redirect('movie', slug=movie.slug)
    Rating.objects.update_or_create(user=request.user, movie=movie, defaults={'score': score})
    if 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({'score': score}, headers={'Cache-Control': 'private, no-store'})
    return redirect('movie', slug=movie.slug)


@login_required
@require_POST
def delete_comment(request, pk):
    comment = get_object_or_404(Comment.objects.select_related('movie'), pk=pk)
    if comment.user_id != request.user.pk and not request.user.has_perm('cinema.delete_comment'):
        if comment.moderation_status != Comment.Status.PUBLISHED:
            raise Http404
        raise PermissionDenied
    slug = comment.movie.slug
    comment.delete()
    return redirect('movie', slug=slug)
