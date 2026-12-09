import { createApp } from 'vue'
import { localUrl } from '../shared/local-url'
import MovieRating, { type RatingResult } from './MovieRating.vue'

/** Swaps the server-rendered star buttons for the saving-in-place stars. Used on the film and watch pages. */
export function mountMovieRating() {
  const form = document.querySelector<HTMLFormElement>('[data-vue-rating]')
  const controls = form?.querySelector<HTMLElement>('[data-rating-controls]')
  const endpoint = localUrl(form?.getAttribute('action') || undefined)
  if (!form || !controls || !endpoint) return
  const root = document.createElement('span')
  root.className = 'public-control-mount'
  const app = createApp(MovieRating, {
    endpoint, current: Number(form.dataset.currentScore || 0),
    onSaved: (result: RatingResult) => updateSummary(form.parentElement?.querySelector('[data-rating-summary]'), result),
  })
  app.mount(root)
  if (root.querySelector('input[name="score"]')) {
    controls.replaceWith(root)
    form.dataset.vueRating = 'mounted'
  } else app.unmount()
}

/** Shows the new Lumière average next to the stars, formatted like the server does for the page language. */
function updateSummary(summary: HTMLElement | null | undefined, { average, count }: RatingResult) {
  if (!summary || typeof average !== 'number' || !Number.isFinite(average) || !Number.isInteger(count) || !count) return
  const decimals = new Intl.NumberFormat(document.documentElement.lang || undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  const averageText = summary.querySelector('[data-rating-average]')
  const countText = summary.querySelector('[data-rating-count]')
  if (!averageText || !countText) return
  averageText.textContent = decimals.format(average)
  countText.textContent = String(count)
  summary.querySelector<HTMLElement>('[data-rating-empty]')?.toggleAttribute('hidden', true)
  for (const part of summary.querySelectorAll<HTMLElement>('[data-rating-filled]')) part.hidden = false
}
