<script setup lang="ts">
// The activity tab's part of a game round: what the rules are, and the way into the
// board. The board itself lives beside the feed, so people can keep talking while
// they play; this card is only the door to it ([R30.50]).

import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { SButton } from '@shared/ui'
import type { GameRules } from '../types'

const props = defineProps<{ rules: GameRules }>()

defineEmits<{ open: [] }>()

const { t } = useI18n()

const dismantleLine = computed(() =>
  props.rules.max_dismantles == null
    ? null
    : t('activities.game.ruleDismantleLimit', { max: props.rules.max_dismantles }),
)
const perTurnLine = computed(() =>
  props.rules.max_dismantles_per_turn == null
    ? null
    : t('activities.game.ruleDismantlePerTurn', { max: props.rules.max_dismantles_per_turn }),
)
</script>

<template>
  <div class="game-status">
    <p class="game-status__title">
      {{ t('activities.game.statusTitle') }}
    </p>
    <ul class="game-status__rules">
      <li>{{ props.rules.unit === 'component' ? t('activities.game.unitComponent') : t('activities.game.unitCharacter') }}</li>
      <li>{{ t('activities.game.ruleMinSet', { n: props.rules.min_set_size }) }}</li>
      <li>{{ t('activities.game.ruleTurnSeconds', { seconds: props.rules.turn_seconds }) }}</li>
      <li v-if="perTurnLine">
        {{ perTurnLine }}
      </li>
      <li v-if="dismantleLine">
        {{ dismantleLine }}
      </li>
    </ul>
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
.game-status__rules {
  margin: 0;
  padding-left: var(--space-4);
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
</style>
