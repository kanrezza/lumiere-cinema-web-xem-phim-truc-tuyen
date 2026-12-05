import { uiText } from '../shared/i18n'
import { postForm } from '../shared/http'
import { localUrl } from '../shared/local-url'

export function bindMovieFavorites(root: Document = document) {
  const pending = new WeakSet<HTMLFormElement>()

  async function submit(event: SubmitEvent) {
    const form = event.target
    if (!(form instanceof HTMLFormElement) || !form.matches('[data-movie-favorite]')) return
    const endpoint = localUrl(form.getAttribute('action') || undefined)
    const button = form.querySelector<HTMLButtonElement>('[data-favorite-button]')
    const label = button?.querySelector<HTMLElement>('[data-favorite-label]')
    const status = form.querySelector<HTMLElement>('[data-favorite-status]')
    if (!endpoint || !button || !label || !status) return
    event.preventDefault()
    if (pending.has(form)) return

    const saved = button.getAttribute('aria-pressed') === 'true'
    const initialLabel = label.textContent
    pending.add(form)
    button.disabled = true
    button.setAttribute('aria-busy', 'true')
    label.textContent = uiText('Đang cập nhật…')
    status.textContent = ''
    status.hidden = true
    delete form.dataset.favoriteError
    try {
      const result = await postForm<{ saved: boolean }>(endpoint, { saved: saved ? '0' : '1' })
      if (typeof result.saved !== 'boolean') throw new Error('Missing saved state')
      button.setAttribute('aria-pressed', String(result.saved))
      button.setAttribute('aria-label', uiText('{p0} {p1} {p2} yêu thích', { p0: result.saved ? uiText('Bỏ') : uiText('Thêm'), p1: form.dataset.movieTitle || uiText('phim'), p2: result.saved ? uiText('khỏi') : uiText('vào') }))
      label.textContent = result.saved ? uiText('Đã yêu thích') : uiText('Yêu thích')
      status.textContent = result.saved ? uiText('Đã thêm vào tủ phim yêu thích.') : uiText('Đã bỏ khỏi tủ phim yêu thích.')
    } catch {
      label.textContent = initialLabel
      status.textContent = uiText('Chưa thể cập nhật. Vui lòng thử lại.')
      form.dataset.favoriteError = 'true'
    } finally {
      status.hidden = false
      button.disabled = false
      button.removeAttribute('aria-busy')
      pending.delete(form)
    }
  }

  root.addEventListener('submit', submit)
  return () => root.removeEventListener('submit', submit)
}
