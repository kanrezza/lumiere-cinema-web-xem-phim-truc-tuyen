<script setup lang="ts">
import { uiText } from '../shared/i18n'

import { nextTick, onMounted, onUnmounted, ref } from 'vue'
import { bindTrailerTriggers, fetchTrailerMedia, stopTrailerMedia } from '../shared/trailers'
import type { TrailerMedia, TrailerRequest } from '../shared/trailers'
import { observeYouTubePlayer } from '../shared/youtube-player'

const dialog = ref<HTMLDialogElement>()
const media = ref<TrailerMedia>()
const title = ref('Trailer phim')
const loading = ref(false)
const error = ref('')
const fallback = ref('')
const playbackMessage = ref('')
const playbackError = ref('')
const showCredit = ref(false)
let controller: AbortController | undefined
let stopYouTube: (() => void) | undefined
let returnFocus: HTMLAnchorElement | undefined
let unbind: (() => void) | undefined
let pointerStartedOutside = false
let addedScrollLock = false

async function openTrailer(request: TrailerRequest) {
  if (!dialog.value || dialog.value.open) return
  returnFocus = request.trigger
  title.value = request.title
  fallback.value = request.trigger.href
  loading.value = true
  error.value = ''
  media.value = undefined
  playbackMessage.value = ''
  playbackError.value = ''
  showCredit.value = false
  controller = new AbortController()
  const pending = controller
  dialog.value.showModal()
  addedScrollLock = !document.body.classList.contains('trailer-dialog-open')
  document.body.classList.add('trailer-dialog-open')
  try {
    const trailer = await fetchTrailerMedia(request.endpoint, pending.signal)
    if (pending.signal.aborted || controller !== pending || !dialog.value?.open) return
    title.value = trailer.title
    media.value = trailer
    loading.value = false
    await nextTick()
    const video = dialog.value?.querySelector('video')
    if (video) void video.play().catch(() => {
      if (!pending.signal.aborted) playbackMessage.value = uiText('Bấm nút phát trên video để bắt đầu.')
    })
    const iframe = dialog.value?.querySelector('iframe')
    if (iframe) {
      void observeYouTubePlayer(iframe, code => {
        if (pending.signal.aborted || controller !== pending) return
        failPlayback(code === 101 || code === 150
          ? uiText('Chủ kênh chỉ cho phép xem trailer này trên YouTube.')
          : code === 100
            ? uiText('Trailer này đã bị gỡ hoặc chuyển sang riêng tư.')
            : uiText('Chưa thể phát trailer tại đây. Bạn có thể mở trên YouTube.'))
      }, pending.signal).then(cleanup => {
        if (pending.signal.aborted || controller !== pending || playbackError.value) cleanup()
        else stopYouTube = cleanup
      }).catch(() => {
        if (!pending.signal.aborted && controller === pending) {
          failPlayback(uiText('Chưa tải được trình phát. Bạn có thể mở trailer trên YouTube.'))
        }
      })
    }
  } catch {
    if (pending.signal.aborted || controller !== pending) return
    loading.value = false
    error.value = uiText('Chưa tải được trailer. Bạn có thể thử từ trang trailer.')
  }
}

function failPlayback(message: string) {
  if (!dialog.value?.open) return
  playbackError.value = message
  playbackMessage.value = ''
  stopYouTube?.()
  stopYouTube = undefined
  stopTrailerMedia(dialog.value)
}

function isBackdrop(event: MouseEvent) {
  const rect = dialog.value?.getBoundingClientRect()
  return event.target === dialog.value && rect
    && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)
}

function closeOnBackdrop(event: MouseEvent) {
  if (pointerStartedOutside && isBackdrop(event)) dialog.value?.close()
  pointerStartedOutside = false
}

function reset() {
  controller?.abort()
  controller = undefined
  stopYouTube?.()
  stopYouTube = undefined
  if (dialog.value) stopTrailerMedia(dialog.value)
  media.value = undefined
  loading.value = false
  error.value = ''
  playbackMessage.value = ''
  playbackError.value = ''
  showCredit.value = false
  pointerStartedOutside = false
  if (addedScrollLock) document.body.classList.remove('trailer-dialog-open')
  addedScrollLock = false
  if (returnFocus?.isConnected) returnFocus.focus({ preventScroll: true })
  returnFocus = undefined
}

function leavePage() {
  dialog.value?.close()
  reset()
}

onMounted(() => {
  unbind = bindTrailerTriggers(request => { void openTrailer(request) })
  window.addEventListener('pagehide', leavePage)
})
onUnmounted(() => {
  unbind?.()
  window.removeEventListener('pagehide', leavePage)
  reset()
})
</script>

<template>
  <dialog ref="dialog" id="movie-trailer-dialog" class="trailer-dialog" :class="{ 'trailer-dialog-message': loading || error || playbackError }" aria-labelledby="trailer-dialog-title"
          @close="reset" @pointerdown="pointerStartedOutside = Boolean(isBackdrop($event))" @click="closeOnBackdrop">
    <div class="trailer-dialog-surface">
      <header class="trailer-dialog-heading">
        <h2 id="trailer-dialog-title" :title="title">{{ title }}</h2>
        <div class="trailer-dialog-tools">
          <a v-if="media?.external && !playbackError" class="trailer-dialog-external" :href="media.external" target="_blank" rel="noopener noreferrer" :aria-label="uiText('Xem trailer trên YouTube')">YouTube <span aria-hidden="true">↗</span></a>
          <button v-if="media?.credit" class="trailer-dialog-tool" type="button" :aria-label="uiText('Nguồn video')" :title="uiText('Nguồn video')" :aria-expanded="showCredit" aria-controls="trailer-dialog-credit" @click="showCredit = !showCredit">
            <svg class="icon" aria-hidden="true"><use href="#i-info" /></svg>
          </button>
          <button class="trailer-dialog-close trailer-dialog-tool" type="button" :aria-label="uiText('Đóng trailer')" autofocus @click="dialog?.close()">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>
          </button>
        </div>
      </header>
      <p v-if="showCredit && media?.credit" id="trailer-dialog-credit" class="trailer-dialog-credit">{{ media.credit }}</p>
      <div v-if="loading || error || playbackError" class="trailer-dialog-message-body" role="status" aria-live="polite" :aria-busy="loading">
        <p>{{ loading ? uiText('Đang mở trailer…') : error || playbackError }}</p>
        <a v-if="playbackError && media?.external" :href="media.external" target="_blank" rel="noopener noreferrer">{{ uiText('Xem trên YouTube') }} <span aria-hidden="true">↗</span></a>
        <a v-else-if="error || playbackError" :href="fallback">{{ uiText('Mở trang trailer') }} <span aria-hidden="true">↗</span></a>
      </div>
      <div v-else class="trailer-dialog-player">
        <video v-if="media?.kind === 'file'" :src="media.source" :poster="media.poster" :aria-label="`Trailer ${title}`"
               class="trailer-video" controls playsinline preload="none" autoplay
               @error="failPlayback(uiText('Chưa thể phát video. Bạn có thể thử lại từ trang trailer.'))" />
        <iframe v-else-if="media?.kind === 'youtube'" :src="media.source" :title="`Trailer ${title}`" class="trailer-frame"
                sandbox="allow-scripts allow-same-origin allow-presentation" allow="autoplay; encrypted-media; picture-in-picture"
                referrerpolicy="strict-origin-when-cross-origin" allowfullscreen />
      </div>
      <p v-if="playbackMessage" class="trailer-dialog-status" role="status">{{ playbackMessage }}</p>
    </div>
  </dialog>
</template>
