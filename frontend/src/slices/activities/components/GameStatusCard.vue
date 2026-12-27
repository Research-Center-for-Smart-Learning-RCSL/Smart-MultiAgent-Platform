<script setup lang="ts">
// The activity tab's part of a game round: the way into the board. The board lives
// beside the feed, so people can keep talking while they play, and it states the
// rules itself; this card is only the door to it ([R30.50]).

import { useI18n } from 'vue-i18n'
import { SButton } from '@shared/ui'

defineEmits<{ open: [] }>()

const { t } = useI18n()
</script>

<template>
  <div class="game-status">
    <p class="game-status__title">
      {{ t('activities.game.statusTitle') }}
    </p>
    <SButton
      variant="primary"
      data-testid="game-open"
      @click="$emit('open')"
    >
      {{ t('activities.game.open') }}
    </SButton>
  </div>
</template>

<style scoped>
.game-status {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-2);
}
.game-status__title {
  margin: 0;
  font-weight: var(--weight-semibold);
}
</style>
