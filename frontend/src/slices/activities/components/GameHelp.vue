<script setup lang="ts">
// How to play, from the rules in force ([R30.56]). A native disclosure, so it opens
// from the keyboard and a screen reader announces its state with nothing built here.
import { useI18n } from 'vue-i18n'
import type { GameRulesOut } from '@shared/api-client'

defineProps<{ rules: GameRulesOut }>()

const { t } = useI18n()
</script>

<template>
  <details
    class="game-help"
    data-testid="game-help"
  >
    <summary class="game-help__summary">
      {{ t('activities.game.help.title') }}
    </summary>
    <ul class="game-help__list">
      <li>{{ t('activities.game.help.goal') }}</li>
      <li>
        {{ rules.unit === 'component' ? t('activities.game.help.setComponent') : t('activities.game.help.setWord') }}
        {{ t('activities.game.ruleMinSet', { n: rules.min_set_size }) }}
      </li>
      <li>{{ t('activities.game.help.turn') }}</li>
      <li>{{ t('activities.game.help.rearrange') }}</li>
      <li v-if="rules.max_dismantles_per_turn != null">
        {{ t('activities.game.ruleDismantlePerTurn', { max: rules.max_dismantles_per_turn }) }}
      </li>
      <li v-if="rules.max_dismantles != null">
        {{ t('activities.game.ruleDismantleLimit', { max: rules.max_dismantles }) }}
      </li>
      <li>{{ t('activities.game.ruleTurnSeconds', { seconds: rules.turn_seconds }) }}</li>
      <li>{{ t('activities.game.help.penalty') }}</li>
    </ul>
  </details>
</template>

<style scoped>
.game-help {
  font-size: var(--font-size-sm);
}
.game-help__summary {
  cursor: pointer;
  font-weight: var(--weight-semibold);
  color: var(--color-accent);
}
.game-help__list {
  margin: var(--space-2) 0 0;
  padding-left: var(--space-4);
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
</style>
