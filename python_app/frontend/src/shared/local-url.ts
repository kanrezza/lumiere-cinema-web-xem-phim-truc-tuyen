export function localUrl(value: string | undefined) {
  if (!value) return
  try {
    const url = new URL(value, location.origin)
    if (url.origin === location.origin && (url.protocol === 'http:' || url.protocol === 'https:')) return url.href
  } catch { /* Invalid movie metadata should never become a link. */ }
}
