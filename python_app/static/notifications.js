(() => {
  const bell = document.querySelector('[data-notification-summary]')
  const badge = bell?.querySelector('[data-notification-badge]')
  if (!bell || !badge) return

  const label = bell.getAttribute('aria-label')
  let pending = false
  async function refresh() {
    if (document.hidden || pending) return
    pending = true
    try {
      const response = await fetch(bell.dataset.notificationSummary, {
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      })
      if (!response.ok || response.redirected) return
      const { unread } = await response.json()
      if (!Number.isInteger(unread) || unread < 0) return
      badge.hidden = unread === 0
      badge.textContent = unread > 99 ? '99+' : String(unread)
      bell.setAttribute('aria-label', unread ? `${label} (${unread})` : label)
    } catch {
      // A failed refresh leaves the last count in place until the next poll.
    } finally {
      pending = false
    }
  }

  document.addEventListener('visibilitychange', refresh)
  window.addEventListener('pageshow', refresh)
  window.setInterval(refresh, 30_000)
  refresh()
})()
