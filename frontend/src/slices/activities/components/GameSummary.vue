<script setup lang="ts">
// What the team did in a finished game ([R30.56]): counts only.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { GameSummaryOut } from '@shared/api-client'

const props = defineProps<{
  summary: GameSummaryOut
  /** Why the game ended, shown under the title; the board states it elsewhere. */
  endLine?: string | null
  /** Heading override, for a result read after its round has ended. */
  title?: string | null
}>()

const { t } = useI18n()

const rows = computed(() => [
  { key: 'turns', value: props.summary.turns },
  { key: 'plays', value: props.summary.plays },
  { key: 'draws', value: props.summary.draws },
  { key: 'passes', value: props.summary.passes },
  { key: 'automatic', value: props.summary.automatic },
  { key: 'penalties', value: props.summary.penalties },
  { key: 'dismantlesUsed', value: props.summary.dismantles_used },
  { key: 'tilesLeft', value: props.summary.tiles_left },
])
</script>

<template>
  <section
    class="game-summary"
    data-testid="game-summary"
  >
    <h3 class="game-summary__title">
      {{ title ?? t('activities.game.summary.title') }}
    </h3>
    <p
      v-if="endLine"
      class="game-summary__end"
      data-testid="game-summary-end"
    >
      {{ endLine }}
    </p>
    <dl class="game-summary__list">
      <div
        v-for="row in rows"
        :key="row.key"
        class="game-summary__row"
      >
        <dt>{{ t(`activities.game.summary.${row.key}`) }}</dt>
        <dd :data-testid="`game-summary-${row.key}`">
          {{ row.value }}
        </dd>
      </div>
    </dl>
  </section>
</template>

<style scoped>
.game-summary {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
}
.game-summary__title {
  margin: 0;
  font-size: var(--font-size-sm);
  font-weight: var(--weight-semibold);
}
.game-summary__end {
  margin: 0;
}
.game-summary__list {
  margin: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr));
  gap: var(--space-1) var(--space-3);
}
.game-summary__row {
  display: flex;
  justify-content: space-between;
  gap: var(--space-2);
  font-size: var(--font-size-sm);
}
.game-summary__row dt {
  color: var(--color-muted);
}
.game-summary__row dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
  font-weight: var(--weight-semibold);
}
</style>
