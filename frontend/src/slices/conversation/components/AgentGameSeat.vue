<script setup lang="ts">
// Whether one bound agent takes a seat in this room's tile games ([R30.58]).
//
// Creator-only and never for an observer: the parent renders it only for the room
// creator, the server omits `plays_games` from everyone else's listing, and it
// refuses the switch on an observer binding. No confirm, unlike draft access:
// a seat reads nothing new, since every agent in the room already sees the game.

import { useI18n } from 'vue-i18n'
import { SToggle } from '@shared/ui'
import type { BoundAgent } from '../composables/useChatroomBindings'

defineProps<{
  agent: BoundAgent
  busy: boolean
}>()

const emit = defineEmits<{
  save: [plays: boolean]
}>()

const { t } = useI18n()
</script>

<template>
  <div class="game-seat">
    <SToggle
      :model-value="agent.plays_games === true"
      size="sm"
      :disabled="busy"
      data-testid="agent-game-seat"
      @update:model-value="(plays: boolean) => emit('save', plays)"
    >
      {{ t('conversation.gameSeat.label') }}
    </SToggle>
    <p class="access-row__desc">
      {{ t('conversation.gameSeat.help') }}
    </p>
  </div>
</template>

<style scoped>
.game-seat {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  align-items: flex-start;
}
</style>
