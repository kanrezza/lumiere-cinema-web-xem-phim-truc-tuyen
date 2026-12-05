<script setup lang="ts">
import { uiText } from '../shared/i18n'

import { nextTick, onMounted, onUnmounted, shallowRef } from 'vue'
import type { RoomMember } from './room-types'
import type { VoiceMemberState } from './voice-types'

const voiceLabels = {
  muted: uiText('Chủ phòng đã tắt mic'), off: uiText('Chưa vào thoại'),
  speaking: uiText('Mic đang bật'), listening: uiText('Đang nghe'),
}

const { room, count } = defineProps<{ room: HTMLElement; count: HTMLElement | null }>()
const currentUser = room.dataset.user ?? ''
const host = room.dataset.hostUser ?? ''
const isHost = room.dataset.host === 'true'
const roster = shallowRef<RoomMember[]>([])
const voiceMembers = shallowRef(new Map<string, VoiceMemberState>())
const listeners = new AbortController()

function initial(name: string) {
  return Array.from(name.trim())[0]?.toUpperCase() || '?'
}

function roleFor(id: number) {
  const role = String(id) === host ? uiText('Chủ phòng') : uiText('Thành viên')
  return String(id) === currentUser ? uiText('{p0} · Bạn', { p0: role }) : role
}

async function applyRoster(event: Event) {
  const update = (event as CustomEvent<RoomMember[]>).detail
  roster.value = update
  if (count) count.textContent = String(update.length)
  await nextTick()
  room.dispatchEvent(new Event('lumiere:room-members'))
}

function kick(member: RoomMember, event: MouseEvent) {
  room.dispatchEvent(new CustomEvent('lumiere:room-kick', {
    detail: { member, button: event.currentTarget },
  }))
}

function voiceState(id: number) {
  return voiceMembers.value.get(String(id))
}

function applyVoice(event: Event) {
  const states = (event as CustomEvent<VoiceMemberState[]>).detail
  voiceMembers.value = new Map(states.map(state => [state.id, state]))
}

onMounted(() => {
  room.addEventListener('lumiere:roster-update', applyRoster, { signal: listeners.signal })
  room.addEventListener('lumiere:voice-members', applyVoice, { signal: listeners.signal })
})
onUnmounted(() => listeners.abort())
</script>

<template>
  <div v-for="member in roster" :key="member.user_id" class="room-member"
       :data-member-id="member.user_id" :data-member-name="member.user__username">
    <span class="room-member-avatar" aria-hidden="true">{{ initial(member.user__username) }}</span>
    <span class="room-member-info">
      <strong class="room-member-name">{{ member.user__username }}</strong>
      <span class="room-member-role">{{ roleFor(member.user_id) }}</span>
    </span>
    <span class="room-member-voice-state" data-member-voice-state :data-state="voiceState(member.user_id)?.mode ?? 'off'">
      {{ voiceLabels[voiceState(member.user_id)?.mode ?? 'off'] }}
    </span>
    <div class="room-member-actions" data-member-actions>
      <button v-if="isHost && String(member.user_id) !== currentUser" type="button" class="room-mic-action"
              :data-voice-mute="member.user_id" :data-muted="String(voiceState(member.user_id)?.mode === 'muted')"
              :disabled="voiceState(member.user_id)?.disabled ?? true"
              :aria-label="uiText('{p0} cho {p1}', { p0: voiceState(member.user_id)?.mode === 'muted' ? uiText('Cho phép bật mic') : uiText('Tắt mic'), p1: member.user__username })">
        {{ voiceState(member.user_id)?.mode === 'muted' ? uiText('Cho phép bật mic') : uiText('Tắt mic') }}
      </button>
      <button v-if="isHost && String(member.user_id) !== currentUser"
              type="button" class="room-member-action room-member-kick" :title="uiText('Loại khỏi phòng')"
              :aria-label="uiText('Loại {p0} khỏi phòng', { p0: member.user__username })" @click="kick(member, $event)">{{ uiText('×') }}</button>
    </div>
  </div>
</template>
