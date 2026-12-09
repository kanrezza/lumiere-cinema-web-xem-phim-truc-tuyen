<script setup lang="ts">
import { uiText } from '../shared/i18n'

import { computed, reactive, watch } from 'vue'
import type { CatalogData } from './types'

const props = defineProps<{ catalogPath: string; data: CatalogData }>()
const emit = defineEmits<{ apply: [params: URLSearchParams] }>()
function formValues(data: CatalogData) {
  const sorts = data.values.q ? ['rating', 'popular', 'newest'] : ['rating', 'popular']
  return { ...data.values, sort: sorts.includes(data.values.sort) ? data.values.sort : '' }
}
const values = reactive(formValues(props.data))
const advancedFilters = computed(() => Boolean(
  values.category || values.country || values.year || values.kind
  || values.sort === 'rating' || values.sort === 'popular' || (values.q && values.sort === 'newest'),
))
const hasFilters = computed(() => advancedFilters.value || Boolean(
  values.q || values.access || values.actor || values.availability || values.release || values.trailer,
))
watch(() => props.data, data => Object.assign(values, formValues(data)))
watch(() => values.q.trim(), query => {
  if (!query && values.sort === 'newest') values.sort = ''
})

function apply(event: Event) {
  const form = event.currentTarget as HTMLFormElement
  const params = new URLSearchParams()
  for (const [key, value] of new FormData(form)) {
    if (typeof value === 'string' && value.trim()) params.append(key, value.trim())
  }
  if (!params.size) params.set('sort', 'newest')
  emit('apply', params)
}
</script>

<template>
  <form id="browse-search" class="browse-filters catalog-filters" method="get" :action="catalogPath" @submit.prevent="apply">
    <input type="hidden" name="access" :value="values.access">
    <input type="hidden" name="actor" :value="values.actor">
    <input type="hidden" name="availability" :value="values.availability">
    <input type="hidden" name="release" :value="values.release">
    <input type="hidden" name="trailer" :value="values.trailer">
    <label class="browse-query">
      <span class="sr-only">{{ uiText('Tìm phim') }}</span>
      <svg class="icon" aria-hidden="true"><use href="#i-search" /></svg>
      <input v-model="values.q" type="search" name="q" :placeholder="uiText('Tìm phim, diễn viên…')">
    </label>
    <label class="catalog-filter-toggle" :class="{ 'has-filters': advancedFilters }">
      <input class="sr-only" type="checkbox">
      <span>{{ uiText('Bộ lọc') }} <svg class="icon" aria-hidden="true"><use href="#i-arrow" /></svg></span>
    </label>
    <label class="catalog-filter">
      <span class="sr-only">{{ uiText('Thể loại') }}</span>
      <select v-model="values.category" name="category">
        <option value="">{{ uiText('Thể loại') }}</option>
        <option v-for="option in data.categories" :key="option.value" :value="option.value">{{ uiText(option.label) }}</option>
      </select>
    </label>
    <label class="catalog-filter">
      <span class="sr-only">{{ uiText('Quốc gia') }}</span>
      <select v-model="values.country" name="country">
        <option value="">{{ uiText('Quốc gia') }}</option>
        <option v-for="option in data.countries" :key="option.value" :value="option.value">{{ uiText(option.label) }}</option>
      </select>
    </label>
    <label class="catalog-filter">
      <span class="sr-only">{{ uiText('Năm phát hành') }}</span>
      <select v-model="values.year" name="year">
        <option value="">{{ uiText('Năm') }}</option>
        <option v-for="year in data.years" :key="year" :value="String(year)">{{ year }}</option>
      </select>
    </label>
    <label class="catalog-filter">
      <span class="sr-only">{{ uiText('Định dạng') }}</span>
      <select v-model="values.kind" name="kind">
        <option value="">{{ uiText('Định dạng') }}</option>
        <option value="movie">{{ uiText('Phim lẻ') }}</option>
        <option value="series">{{ uiText('Phim bộ') }}</option>
      </select>
    </label>
    <label class="catalog-filter">
      <span class="sr-only">{{ uiText('Sắp xếp') }}</span>
      <select v-model="values.sort" name="sort" :title="uiText('Xem nhiều nhất: theo tổng lượt nhấp vào poster hoặc thẻ phim.')">
        <option value="">{{ uiText(values.q.trim() ? 'Phù hợp nhất' : 'Xem được trước') }}</option>
        <option v-if="values.q.trim()" value="newest">{{ uiText('Mới nhất') }}</option>
        <option value="rating">{{ uiText('Đánh giá cao') }}</option>
        <option value="popular">{{ uiText('Xem nhiều nhất') }}</option>
      </select>
    </label>
    <button class="catalog-apply" type="submit">{{ uiText('Áp dụng') }} <svg class="icon" aria-hidden="true"><use href="#i-arrow" /></svg></button>
    <a v-if="hasFilters" class="reset-filter" :href="catalogPath">{{ uiText('Xóa bộ lọc') }}</a>
  </form>
</template>
