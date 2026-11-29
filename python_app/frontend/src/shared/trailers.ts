import { localUrl } from './local-url'

export interface TrailerMedia {
  title: string
  kind: 'file' | 'youtube'
  source: string
  poster?: string
  credit: string
  external?: string
}

export interface TrailerRequest {
  trigger: HTMLAnchorElement
  endpoint: string
  title: string
}

export function youtubeTrailerUrl(value: unknown) {
  if (typeof value !== 'string') return
  try {
    const url = new URL(value)
    if (url.origin !== 'https://www.youtube-nocookie.com' || url.username || url.password
        || !/^\/embed\/[A-Za-z0-9_-]{11}$/.test(url.pathname)) return
    url.search = ''
    url.hash = ''
    url.searchParams.set('autoplay', '1')
    url.searchParams.set('rel', '0')
    url.searchParams.set('enablejsapi', '1')
    url.searchParams.set('origin', location.origin)
    return url.href
  } catch { /* Only the supported privacy-enhanced player may be embedded. */ }
}

export function parseTrailerMedia(value: unknown): TrailerMedia {
  if (!value || typeof value !== 'object') throw new Error('Missing trailer')
  const data = value as Record<string, unknown>
  const file = typeof data.video_url === 'string' ? localUrl(data.video_url) : undefined
  const embed = youtubeTrailerUrl(data.embed_url)
  if (!file && !embed) throw new Error('Unsupported trailer source')
  const title = typeof data.title === 'string' ? data.title.trim() : ''
  let external: string | undefined
  if (!file && embed) {
    const videoId = new URL(embed).pathname.split('/').pop()!
    external = `https://www.youtube.com/watch?v=${videoId}`
  }
  return {
    title: title || 'Trailer phim',
    kind: file ? 'file' : 'youtube',
    source: (file || embed)!,
    poster: typeof data.poster_url === 'string' ? localUrl(data.poster_url) : undefined,
    credit: typeof data.credit === 'string' ? data.credit : '',
    external,
  }
}

export async function fetchTrailerMedia(endpoint: string, signal: AbortSignal) {
  const url = localUrl(endpoint)
  if (!url) throw new Error('Unsupported trailer endpoint')
  const response = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' }, signal })
  if (!response.ok || response.redirected) throw new Error('Trailer unavailable')
  return parseTrailerMedia(await response.json())
}

export function bindTrailerTriggers(open: (request: TrailerRequest) => void, root: Document = document) {
  function activate(event: MouseEvent) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey
        || !(event.target instanceof Element)) return
    const trigger = event.target.closest<HTMLAnchorElement>('a[data-trailer-open]')
    const endpoint = localUrl(trigger?.dataset.trailerEndpoint)
    if (!trigger || !endpoint || !localUrl(trigger.getAttribute('href') || undefined)
        || trigger.hasAttribute('download') || (trigger.target && trigger.target !== '_self')) return
    event.preventDefault()
    open({ trigger, endpoint, title: trigger.dataset.trailerTitle || 'Trailer phim' })
  }
  root.addEventListener('click', activate)
  return () => root.removeEventListener('click', activate)
}

export function stopTrailerMedia(root: ParentNode) {
  for (const video of root.querySelectorAll<HTMLVideoElement>('video')) {
    video.pause()
    video.removeAttribute('src')
    for (const source of video.querySelectorAll('source')) source.removeAttribute('src')
    video.load()
  }
  // Stop playback immediately; Vue also removes this element when the dialog closes.
  for (const iframe of root.querySelectorAll<HTMLIFrameElement>('iframe')) iframe.removeAttribute('src')
}
