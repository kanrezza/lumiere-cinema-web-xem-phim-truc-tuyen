<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { uiText } from '../shared/i18n'
import { localUrl } from '../shared/local-url'

interface SuggestedMovie {
  id: number
  title: string
  meta: string
  url: string
  ready: boolean
  series: boolean
  waiting: boolean
  notify_url: string
}
interface OpenRequest { title: string; people: number; joined: boolean }
interface Payload { query: string; movies: SuggestedMovie[]; requests: OpenRequest[] }

const props = defineProps<{ endpoint: string; field: HTMLInputElement; form: HTMLFormElement }>()
const result = ref<Payload | null>(null)
const failed = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
let request: AbortController | undefined

const hasMatches = computed(() => Boolean(result.value && (result.value.movies.length || result.value.requests.length)))
const announcement = computed(() => {
  if (!result.value) return ''
  const movies = result.value.movies.length
  const requests = result.value.requests.length
  if (!movies && !requests) return ''
  return uiText('{p0} phim có sẵn, {p1} yêu cầu tương tự.', { p0: movies, p1: requests })
})

function queue() {
  if (timer) clearTimeout(timer)
  request?.abort()
  const query = props.field.value.trim().slice(0, 200)
  if (query.length < 2) {
    result.value = null
    return
  }
  timer = setTimeout(() => void load(query), 260)
}

async function load(query: string) {
  const controller = new AbortController()
  request = controller
  const url = new URL(props.endpoint, location.origin)
  url.searchParams.set('q', query)
  try {
    const response = await fetch(url, { credentials: 'same-origin', signal: controller.signal, headers: { Accept: 'application/json' } })
    if (!response.ok) throw new Error('Suggestions unavailable')
    const payload: Payload = await response.json()
    if (request !== controller) return
    failed.value = false
    result.value = payload
  } catch (error) {
    if (request === controller && !(error instanceof DOMException && error.name === 'AbortError')) {
      failed.value = true
      result.value = null
    }
  }
}

// Joining reuses the normal request form, so the request is stored exactly like a typed one.
function join(title: string) {
  props.field.value = title
  let marker = props.form.querySelector<HTMLInputElement>('input[name="join"]')
  if (!marker) {
    marker = document.createElement('input')
    marker.type = 'hidden'
    marker.name = 'join'
    props.form.append(marker)
  }
  marker.value = '1'
  props.form.requestSubmit()
}

onMounted(() => {
  props.field.addEventListener('input', queue)
  props.field.setAttribute('aria-describedby', [props.field.getAttribute('aria-describedby'), 'request-suggestions-status'].filter(Boolean).join(' '))
  if (props.field.value.trim().length >= 2) queue()
})
onBeforeUnmount(() => {
  props.field.removeEventListener('input', queue)
  if (timer) clearTimeout(timer)
  request?.abort()
})
</script>

<template>
  <p id="request-suggestions-status" class="sr-only" role="status" aria-live="polite">{{ announcement }}</p>
  <div v-if="hasMatches" class="request-suggestions">
    <section v-if="result?.movies.length" aria-labelledby="request-suggest-movies">
      <h3 id="request-suggest-movies">{{ uiText('Có thể phim đã có trên Lumière') }}</h3>
      <ul>
        <li v-for="movie in result.movies" :key="movie.id">
          <div>
            <a :href="localUrl(movie.url)">{{ movie.title }}</a>
            <small>{{ movie.meta }} · {{ uiText(movie.ready ? 'Đã có bản xem' : 'Đang chuẩn bị') }}</small>
          </div>
          <a v-if="movie.ready" class="request-suggestion-action" :href="localUrl(movie.url)">{{ uiText('Xem phim') }}</a>
          <span v-else-if="movie.waiting" class="request-suggestion-done">{{ uiText('Sẽ báo khi có phim') }}</span>
          <button v-else-if="movie.notify_url" class="request-suggestion-action" type="submit" name="action" value="notify"
                  :formaction="localUrl(movie.notify_url)" formnovalidate>{{ uiText('Báo tôi khi có phim') }}</button>
          <a v-else class="request-suggestion-action" :href="localUrl(movie.url)">{{ uiText('Theo dõi phim') }}</a>
        </li>
      </ul>
    </section>
    <section v-if="result?.requests.length" aria-labelledby="request-suggest-requests">
      <h3 id="request-suggest-requests">{{ uiText('Người khác cũng đang chờ') }}</h3>
      <ul>
        <li v-for="entry in result.requests" :key="entry.title">
          <div>
            <strong>{{ entry.title }}</strong>
            <small>{{ uiText('{p0} người đã yêu cầu', { p0: entry.people }) }}</small>
          </div>
          <span v-if="entry.joined" class="request-suggestion-done">{{ uiText('Bạn đã yêu cầu') }}</span>
          <button v-else class="request-suggestion-action" type="button" @click="join(entry.title)">{{ uiText('Tôi cũng muốn xem') }}</button>
        </li>
      </ul>
    </section>
  </div>
  <p v-else-if="failed" class="request-hint">{{ uiText('Chưa tải được gợi ý. Bạn vẫn có thể gửi yêu cầu.') }}</p>
</template>
