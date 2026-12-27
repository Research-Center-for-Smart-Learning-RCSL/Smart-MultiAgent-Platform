<script setup lang="ts">
// The public move log ([R30.56]): newest first, and never a drawn tile, because the
// server sends none. A penalty draw is told apart from a chosen one.
import { useI18n } from 'vue-i18n'
import type { MoveOut } from '@shared/api-client'

const props = defineProps<{
  moves: readonly MoveOut[]
  /** Display name by seat. */
  names: Readonly<Record<number, string>>
  unit: 'component' | 'character'
}>()

const { t } = useI18n()

function faces(sets: MoveOut['added']): string {
  const joiner = props.unit === 'component' ? '+' : ''
  return sets.map((set) => set.tiles.map((tile) => tile.value).join(joiner)).join(' / ')
}

function line(move: MoveOut): string {
  const name = props.names[move.seat] ?? t('activities.game.playerFallback', { n: move.seat + 1 })
  if (move.kind === 'play') {
    return move.removed.length > 0
      ? t('activities.game.log.playRearranged', { name, added: faces(move.added), removed: faces(move.removed) })
      : t('activities.game.log.play', { name, added: faces(move.added) })
  }
  if (move.penalty) {
    // With the pile empty a penalty draws nothing and is recorded as a pass.
    return move.kind === 'pass' ? t('activities.game.log.penaltyPass', { name }) : t('activities.game.log.penalty', { name })
  }
  if (move.kind === 'draw') {
    return move.automatic ? t('activities.game.log.drawTimeout', { name }) : t('activities.game.log.draw', { name })
  }
  return move.automatic ? t('activities.game.log.passTimeout', { name }) : t('activities.game.log.pass', { name })
}
</script>

<template>
  <!-- Closed by default: the board above already shows the table as it is. -->
  <details
    class="game-log"
    data-testid="game-log"
  >
    <summary class="game-log__title">
      {{ t('activities.game.log.title') }}
    </summary>
    <p
      v-if="moves.length === 0"
      class="game-log__empty"
    >
      {{ t('activities.game.log.empty') }}
    </p>
    <ol
      v-else
      class="game-log__list"
    >
      <li
        v-for="move in [...moves].reverse()"
        :key="move.n"
        class="game-log__item"
        :class="{ 'game-log__item--penalty': move.penalty }"
        data-testid="game-log-item"
      >
        <span class="game-log__turn">{{ t('activities.game.turnNumber', { n: move.turn }) }}</span>
        {{ line(move) }}
      </li>
    </ol>
  </details>
</template>

<style scoped>
.game-log {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.game-log__title {
  margin: 0;
  cursor: pointer;
  font-size: var(--font-size-sm);
  font-weight: var(--weight-semibold);
  color: var(--color-muted);
}
.game-log__empty {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.game-log__list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  max-height: 12rem;
  overflow-y: auto;
}
.game-log__item {
  font-size: var(--font-size-sm);
}
.game-log__item--penalty {
  color: var(--color-warning-on);
}
.game-log__turn {
  color: var(--color-muted);
  margin-right: var(--space-2);
  font-variant-numeric: tabular-nums;
}
</style>
