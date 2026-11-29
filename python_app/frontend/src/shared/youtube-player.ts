interface YouTubePlayer {
  destroy(): void
}

interface YouTubeAPI {
  Player: new (frame: HTMLIFrameElement, options: {
    events: { onError: (event: { data: number }) => void }
  }) => YouTubePlayer
}

declare global {
  interface Window {
    YT?: YouTubeAPI
    onYouTubeIframeAPIReady?: () => void
  }
}

const apiSource = 'https://www.youtube.com/iframe_api'
let apiPromise: Promise<YouTubeAPI> | undefined
let retrySource: string | undefined

function officialWidgetSource() {
  for (const script of Array.from(document.scripts)) {
    try {
      const url = new URL(script.src)
      if (url.origin === 'https://www.youtube.com' && !url.username && !url.password
          && /^\/s\/player\/[A-Za-z0-9_-]+\/www-widgetapi\.vflset\/www-widgetapi\.js$/.test(url.pathname)
          && !url.search && !url.hash) return url.href
    } catch { /* Ignore unrelated page scripts. */ }
  }
}

function loadYouTubeAPI(): Promise<YouTubeAPI> {
  if (window.YT?.Player) return Promise.resolve(window.YT)
  if (apiPromise) return apiPromise
  const pending = new Promise<YouTubeAPI>((resolve, reject) => {
    const previous = window.onYouTubeIframeAPIReady
    const script = document.createElement('script')
    let settled = false
    const ready = () => {
      try { previous?.() } catch { /* Another consumer must not prevent this player from starting. */ }
      finish()
    }
    const cleanup = () => {
      clearTimeout(timer)
      script.onerror = null
      script.onload = null
      if (window.onYouTubeIframeAPIReady === ready) window.onYouTubeIframeAPIReady = previous
    }
    function finish(error?: Error) {
      if (settled) return
      if (!error && !window.YT?.Player) return
      settled = true
      cleanup()
      if (error) {
        // The official bootstrap sets a loading guard before it inserts its widget
        // script. Retry that same validated child URL if the child failed to load.
        retrySource = officialWidgetSource()
        script.remove()
        reject(error)
      } else {
        retrySource = undefined
        resolve(window.YT!)
      }
    }
    const timer = setTimeout(() => finish(new Error('YouTube player timed out')), 8000)
    window.onYouTubeIframeAPIReady = ready
    script.src = retrySource || apiSource
    script.async = true
    script.referrerPolicy = 'strict-origin-when-cross-origin'
    script.onerror = () => finish(new Error('YouTube player could not load'))
    script.onload = () => finish()
    document.head.appendChild(script)
  })
  const reusable = pending.catch(error => {
    if (apiPromise === reusable) apiPromise = undefined
    throw error
  })
  apiPromise = reusable
  return reusable
}

function waitForAPI(signal: AbortSignal): Promise<YouTubeAPI> {
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException('YouTube player was closed', 'AbortError'))
    if (signal.aborted) return abort()
    signal.addEventListener('abort', abort, { once: true })
    loadYouTubeAPI().then(api => {
      signal.removeEventListener('abort', abort)
      if (!signal.aborted) resolve(api)
    }, error => {
      signal.removeEventListener('abort', abort)
      reject(error)
    })
  })
}

/** Observe a user-opened iframe through the documented YouTube IFrame API. */
export async function observeYouTubePlayer(frame: HTMLIFrameElement, onError: (code: number) => void, signal: AbortSignal): Promise<() => void> {
  const api = await waitForAPI(signal)
  if (signal.aborted) throw new DOMException('YouTube player was closed', 'AbortError')
  let active = true
  let player: YouTubePlayer | undefined
  let destroyed = false
  const destroy = () => {
    if (!player || destroyed) return
    destroyed = true
    try { player.destroy() } catch { /* The dialog may already have removed its iframe. */ }
  }
  const cleanup = () => {
    if (!active) return
    active = false
    signal.removeEventListener('abort', cleanup)
    destroy()
  }
  signal.addEventListener('abort', cleanup, { once: true })
  try {
    player = new api.Player(frame, { events: { onError: event => {
      if (active && !signal.aborted && Number.isInteger(event.data)) onError(event.data)
    } } })
    if (!active || signal.aborted) {
      cleanup()
      destroy()
    }
    return cleanup
  } catch (error) {
    cleanup()
    throw error
  }
}
