<script setup lang="ts">
import { onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { csrfToken, formParams } from '../shared/http'
import type { FormFields } from '../shared/http'
import { uiText } from '../shared/i18n'

interface Film {
  title: string
  episode_title: string
  poster_url: string
}

interface Nomination extends Film {
  id: number
  score: number
  can_vote: boolean
  can_select: boolean
}

interface Ballot {
  round_number: number
  nominations: Nomination[]
  my_nomination: number | null
  selected: Film | null
  error?: string
  message?: string
}

const { room, endpoint } = defineProps<{ room: HTMLElement, endpoint: string }>()
const ballot = shallowRef<Ballot>()
const message = ref('')
const failed = ref(false)
const busy = ref(false)
const events = new AbortController()
let timer: ReturnType<typeof setTimeout> | undefined
let reading: AbortController | undefined

function apply(next: Ballot) {
  if (Number.isSafeInteger(next.round_number) && Array.isArray(next.nominations)) {
    ballot.value = next
  }
}

function feedback(text: string, error = false, fromPicker = false) {
  message.value = text
  failed.value = error
  if (!fromPicker) return
  const picker = room.querySelector<HTMLElement>('[data-room-picker]')
  const status = picker?.querySelector<HTMLElement>('[data-room-picker-status]')
  if (status && picker && !picker.hidden) {
    status.textContent = text
    status.dataset.error = String(error)
  }
}

async function refresh() {
  if (events.signal.aborted) return
  if (busy.value) {
    timer = setTimeout(refresh, 6000)
    return
  }
  const controller = new AbortController()
  reading = controller
  try {
    const response = await fetch(endpoint, { credentials: 'same-origin', signal: controller.signal })
    if (!response.ok || response.redirected) throw new Error()
    const next = await response.json() as Ballot
    if (!controller.signal.aborted && !events.signal.aborted) apply(next)
  } catch {
    if (!controller.signal.aborted && !events.signal.aborted && !ballot.value) {
      feedback(uiText('Chưa tải được bình chọn.'), true)
    }
  } finally {
    if (reading === controller) reading = undefined
    if (!events.signal.aborted) timer = setTimeout(refresh, 6000)
  }
}

async function submit(fields: FormFields, pickerForm?: HTMLFormElement) {
  if (busy.value || events.signal.aborted) return
  const button = pickerForm?.querySelector<HTMLButtonElement>('button[type="submit"]')
  if (button) button.disabled = true
  reading?.abort()
  busy.value = true
  const genericError = uiText('Chưa thể cập nhật bình chọn. Vui lòng thử lại.')
  try {
    const response = await fetch(endpoint, {
      method: 'POST', credentials: 'same-origin', signal: events.signal,
      headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken(), Accept: 'application/json' },
      body: formParams(fields),
    })
    if (response.redirected || !response.headers.get('Content-Type')?.includes('application/json')) throw new Error(genericError)
    const next = await response.json() as Ballot
    if (events.signal.aborted) return
    apply(next)
    if (response.ok) {
      feedback(next.message || '')
      if (pickerForm?.isConnected) room.dispatchEvent(new Event('lumiere:room-vote-nominated'))
    } else {
      if (response.status === 409 && next.round_number && pickerForm?.isConnected) {
        const picker = pickerForm.closest('[data-room-picker-content]')
        for (const input of picker?.querySelectorAll<HTMLInputElement>('[name="round_number"]') || []) {
          input.value = String(next.round_number)
        }
      }
      feedback(next.error || genericError, true, Boolean(pickerForm?.isConnected))
    }
  } catch {
    if (!events.signal.aborted) feedback(genericError, true, Boolean(pickerForm?.isConnected))
  } finally {
    busy.value = false
    if (button) button.disabled = false
  }
}

function choose(action: 'vote' | 'select', nomination: number) {
  if (ballot.value) void submit({ action, nomination, round_number: ballot.value.round_number })
}

function stop() {
  events.abort()
  reading?.abort()
  if (timer !== undefined) clearTimeout(timer)
}

onMounted(() => {
  room.addEventListener('submit', event => {
    const form = event.target
    if (!(form instanceof HTMLFormElement) || !form.matches('[data-room-vote-selection]')) return
    event.preventDefault()
    const data = new FormData(form)
    void submit({
      action: 'nominate', episode: String(data.get('episode') || ''),
      round_number: String(data.get('round_number') || ''),
    }, form)
  }, { signal: events.signal })
  document.addEventListener('lumiere:stop', stop, { signal: events.signal })
  window.addEventListener('pagehide', stop, { signal: events.signal })
  void refresh()
})
onUnmounted(stop)
</script>

<template>
  <div :aria-busy="busy">
    <p v-if="message" class="room-vote-status" :class="{ 'is-error': failed }" role="status">{{ message }}</p>
    <p v-if="!ballot && !message" class="room-vote-hint" role="status">{{ uiText('Đang tải bình chọn…') }}</p>
    <template v-if="ballot">
      <p v-if="ballot.selected" class="room-vote-result">{{ uiText('Phim được chọn ở vòng trước') }} <strong>{{ ballot.selected.title }}</strong></p>
      <p v-if="!ballot.nominations.length" class="room-vote-hint">{{ uiText('Chưa có đề cử. Chọn một phim để cả phòng bình chọn.') }}</p>
      <template v-else>
        <p class="room-vote-hint">{{ uiText('Mỗi người có một phiếu và có thể đổi lựa chọn.') }}</p>
        <ol class="room-vote-list">
          <li v-for="entry in ballot.nominations" :key="entry.id" class="room-vote-row">
            <img v-if="entry.poster_url" :src="entry.poster_url" alt="" width="38" height="54" loading="lazy">
            <div class="room-vote-film"><strong>{{ entry.title }}</strong><small v-if="entry.episode_title">{{ entry.episode_title }}</small></div>
            <span class="room-vote-count">{{ entry.score === 1 ? uiText('1 phiếu') : uiText('{p0} phiếu', { p0: entry.score }) }}</span>
            <div class="room-vote-actions">
              <button class="btn secondary small" type="button" :disabled="busy || !entry.can_vote || ballot.my_nomination === entry.id" :aria-pressed="ballot.my_nomination === entry.id" @click="choose('vote', entry.id)">
                {{ ballot.my_nomination === entry.id ? uiText('Đã bỏ phiếu') : entry.can_vote ? uiText('Bỏ phiếu') : uiText('Cần VIP') }}
              </button>
              <button v-if="entry.can_select" class="btn small" type="button" :disabled="busy" @click="choose('select', entry.id)">{{ uiText('Chiếu tiếp theo') }}</button>
            </div>
          </li>
        </ol>
      </template>
    </template>
  </div>
</template>
