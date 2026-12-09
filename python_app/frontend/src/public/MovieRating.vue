<script setup lang="ts">
import { uiText } from '../shared/i18n'

import { computed, ref } from 'vue'
import { postForm } from '../shared/http'

export interface RatingResult { score: number; average?: number; count?: number }

const props = defineProps<{ endpoint: string; current: number }>()
const emit = defineEmits<{ saved: [result: RatingResult] }>()
const saved = ref(props.current >= 1 && props.current <= 5 ? props.current : 0)
const selected = ref(saved.value)
const hovered = ref(0)
const pending = ref(false)
const error = ref(false)
const message = ref('')
const shown = computed(() => hovered.value || selected.value)

async function save(points: number) {
  if (pending.value || points === saved.value) return
  pending.value = true
  error.value = false
  message.value = uiText('Đang lưu…')
  try {
    const result = await postForm<RatingResult>(props.endpoint, { score: points })
    if (!Number.isInteger(result.score) || result.score < 1 || result.score > 5) throw new Error('Invalid score')
    saved.value = result.score
    selected.value = result.score
    message.value = uiText('Đã lưu {p0}/5', { p0: result.score })
    emit('saved', result)
  } catch {
    selected.value = saved.value
    error.value = true
    message.value = uiText('Chưa lưu được. Chọn lại để thử.')
  } finally {
    pending.value = false
    hovered.value = 0
  }
}
</script>

<template>
  <div class="movie-rating-controls" :aria-busy="pending">
    <span class="movie-rating-label">{{ uiText('Đánh giá của bạn') }}</span>
    <fieldset class="movie-rating-stars" :disabled="pending" @mouseleave="hovered = 0">
      <legend class="visually-hidden">{{ uiText('Chấm điểm phim từ 1 đến 5 sao') }}</legend>
      <label v-for="points in 5" :key="points" class="movie-rating-star" :class="{ 'is-filled': points <= shown }"
             @mouseenter="hovered = points">
        <input v-model="selected" type="radio" name="score" :value="points" :aria-label="uiText('Chấm {p0} trên 5 sao', { p0: points })" @change="save(points)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9Z" /></svg>
      </label>
    </fieldset>
    <span class="movie-rating-status" :class="{ 'is-error': error }" role="status" aria-live="polite">{{ message || (saved ? `${saved}/5` : '') }}</span>
  </div>
</template>
