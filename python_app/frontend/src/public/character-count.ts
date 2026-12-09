import { createApp } from 'vue'
import CharacterCount from './CharacterCount.vue'

/** Adds a live "used / limit" count under each textarea that opts in. Used on the film and watch pages. */
export function mountCharacterCounts() {
  for (const field of document.querySelectorAll<HTMLTextAreaElement>('textarea[data-vue-count][maxlength]')) {
    if (field.maxLength <= 0) continue
    const root = document.createElement('span')
    field.after(root)
    createApp(CharacterCount, { field }).mount(root)
  }
}
