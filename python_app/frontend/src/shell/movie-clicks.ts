import { csrfToken } from '../shared/http'
import { localUrl } from '../shared/local-url'

export function bindMoviePosterClicks(root: Document = document) {
  function record(event: MouseEvent) {
    if (!event.isTrusted || event.defaultPrevented || !(event.target instanceof Element)) return
    if (!(event.type === 'click' && event.button === 0) && !(event.type === 'auxclick' && event.button === 1)) return
    const link = event.target.closest<HTMLAnchorElement>('a.movie-card-link[data-poster-click-url]')
    if (!link || !localUrl(link.getAttribute('href') || undefined)) return
    const endpoint = localUrl(link.dataset.posterClickUrl)
    if (!endpoint) return

    // Keep normal navigation, including new tabs and native keyboard activation.
    void fetch(endpoint, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': csrfToken() },
      keepalive: true,
    }).catch(() => { /* Counting must never interrupt opening a movie. */ })
  }

  root.addEventListener('click', record)
  root.addEventListener('auxclick', record)
  return () => {
    root.removeEventListener('click', record)
    root.removeEventListener('auxclick', record)
  }
}
