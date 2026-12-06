(() => {
  const center = document.querySelector('[data-video-center]')
  if (!center) return

  const rows = new Map([...center.querySelectorAll('[data-video-id]')].map(row => [row.dataset.videoId, row]))
  const summary = new Map([...center.querySelectorAll('[data-video-count-key]')].map(link => [
    link.dataset.videoCountKey, link.querySelector('[data-video-count]'),
  ]))
  const error = center.querySelector('[data-video-refresh-error]')
  const number = new Intl.NumberFormat(document.documentElement.lang || 'vi')
  let refreshing = false
  let stopped = false

  function setText(parent, selector, value, hideEmpty = false) {
    const element = parent.querySelector(selector)
    const text = typeof value === 'string' ? value : ''
    if (element.textContent !== text) element.textContent = text
    if (hideEmpty) element.hidden = !text
  }

  function updateRenditions(row, renditions) {
    const list = row.querySelector('[data-video-renditions]')
    const items = Array.isArray(renditions) ? renditions : []
    const key = JSON.stringify(items)
    if (list.dataset.items === key) return
    list.dataset.items = key
    list.hidden = items.length === 0
    list.replaceChildren(...items.map(({ label, size }) => {
      const item = document.createElement('li')
      const resolution = document.createElement('span')
      const bytes = document.createElement('strong')
      resolution.textContent = label
      bytes.textContent = size
      item.append(resolution, ' ', bytes)
      return item
    }))
  }

  function updateRow(entry) {
    const row = rows.get(String(entry.id))
    if (!row) return
    row.dataset.videoStatus = entry.status
    setText(row, '[data-status-label]', entry.status_label)
    setText(row, '[data-stage-label]', entry.stage_label, true)
    setText(row, '[data-video-note]', entry.note, true)
    setText(row, '[data-video-error]', entry.error, true)
    setText(row, '[data-video-source]', entry.source_size || '—')
    const meter = row.querySelector('[data-video-progress]')
    const known = Number.isFinite(entry.percent)
    meter.hidden = !known
    if (known) {
      const percent = Math.max(0, Math.min(100, Math.round(entry.percent)))
      meter.querySelector('progress').value = percent
      setText(meter, '[data-video-percent]', number.format(percent) + '%')
    }
    updateRenditions(row, entry.renditions)

    const versions = row.querySelector('[data-video-versions-link]')
    if (versions && versions !== document.activeElement) versions.hidden = entry.status !== 'ready'
    const form = row.querySelector('[data-video-retry]')
    if (form && !form.contains(document.activeElement)) form.hidden = !entry.can_retry
  }

  function updateSummary(counts) {
    if (!counts) return
    for (const [key, element] of summary) {
      if (Number.isInteger(counts[key])) {
        const text = number.format(counts[key])
        if (element.textContent !== text) element.textContent = text
      }
    }
  }

  async function refresh() {
    if (stopped || refreshing || document.hidden) return
    const ids = [...rows.entries()]
      .filter(([, row]) => ['pending', 'processing'].includes(row.dataset.videoStatus))
      .map(([id]) => id)
    if (!ids.length) return
    refreshing = true
    try {
      const url = new URL(center.dataset.statusUrl, window.location.href)
      url.searchParams.set('ids', ids.join(','))
      const response = await fetch(url, { cache: 'no-store', headers: { Accept: 'application/json' } })
      if (response.redirected || [401, 403].includes(response.status)) stopped = true
      if (stopped || !response.ok) throw new Error()
      const result = await response.json()
      if (!Array.isArray(result.rows)) throw new Error()
      result.rows.forEach(updateRow)
      updateSummary(result.counts)
      error.hidden = true
    } catch {
      error.textContent = center.dataset.refreshError
      error.hidden = false
    } finally {
      refreshing = false
    }
  }

  const timer = window.setInterval(refresh, 3000)
  document.addEventListener('visibilitychange', refresh)
  window.addEventListener('pagehide', event => {
    if (event.persisted) return
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', refresh)
  })
  void refresh()
})()
