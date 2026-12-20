<script setup lang="ts">
// The board of a Chinese Rummy round ([R30.50] to [R30.55]).
//
// Everything a participant does here is selection based, so the whole game is
// playable from the keyboard: pick tiles, put them in a set, send the table. All
// rules of what may go where live in `gameStaging` and on the server; this file only
// renders the state `useGameState` hands it.
//
// The viewer sees their own tiles and a COUNT for everyone else's, which is all the
// server sends, so there is nothing to hide here and nothing to leak.

import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { XMarkIcon } from '@heroicons/vue/24/outline'
import { SButton, SLoadingSpinner } from '@shared/ui'
import { setKey } from '../composables/gameStaging'
import { useGameState } from '../composables/useGameState'
import GameHelp from './GameHelp.vue'
import GameMoveLog from './GameMoveLog.vue'
import GameSetRow, { type SetTile } from './GameSetRow.vue'
import GameSummary from './GameSummary.vue'
import GameTileButton from './GameTileButton.vue'

const props = withDefaults(
  defineProps<{
    chatroomId: string
    activationId: string | null
    /** Display names by participant id. Passed in rather than read: the activities
     *  slice reads no chatroom state of its own. */
    participantNames?: Record<string, string>
    /** Draw the title and close control. Off inside a drawer, which brings its own. */
    showHeader?: boolean
  }>(),
  { participantNames: () => ({}), showHeader: true },
)

defineEmits<{ close: [] }>()

const { t } = useI18n()

const game = useGameState({
  chatroomId: () => props.chatroomId,
  activationId: () => props.activationId,
})

const state = game.state
const selected = computed(() => new Set(game.staging.value?.selected ?? []))
const nothingSelected = computed(() => selected.value.size === 0)

function face(id: number): string {
  return game.faces.value.get(id) ?? ''
}

function seatName(seat: number, subjectId: string): string {
  const named = props.participantNames[subjectId]
  const base = named ?? t('activities.game.playerFallback', { n: seat + 1 })
  return seat === state.value?.my_seat ? t('activities.game.you', { name: base }) : base
}

const turnLine = computed(() => {
  const current = state.value
  if (!current || current.status !== 'active') return null
  if (game.myTurn.value) return t('activities.game.yourTurn')
  const holder = current.seats.find((s) => s.seat === current.seat)
  return holder ? t('activities.game.turnOf', { name: seatName(holder.seat, holder.subject_id) }) : null
})

const clockLine = computed(() => {
  const left = game.secondsLeft.value
  if (left === null) return null
  return left === 0 ? t('activities.game.timeUp') : t('activities.game.secondsLeft', { seconds: left })
})

const dismantleLine = computed(() => {
  const current = state.value
  if (!current) return ''
  const max = current.rules.max_dismantles
  return max == null
    ? t('activities.game.dismantlesUnlimited', { used: current.dismantles_used })
    : t('activities.game.dismantlesLimited', { used: current.dismantles_used, max })
})

const hintLine = computed(() => {
  switch (game.hint.value) {
    case 'loose':
      return t('activities.game.blocker.loose')
    case 'nothing-played':
      return t('activities.game.blocker.nothingPlayed')
    case 'set-too-small':
      return t('activities.game.blocker.setTooSmall', { n: state.value?.rules.min_set_size ?? 2 })
    case 'dismantle-limit':
      return t('activities.game.blocker.dismantleLimit', { max: game.maxTakenApart.value ?? 0 })
    default:
      return null
  }
})

const takenApartLine = computed(() => {
  const max = game.maxTakenApart.value
  if (max == null || !game.myTurn.value) return null
  return t('activities.game.takenApartThisTurn', { used: game.takenApartCount.value, max })
})

/** Rule broken by the play that just cost this viewer's turn. */
const REFUSED_KEYS = new Set(['invalidSet', 'setTooSmall', 'setTooLarge', 'dismantleLimit'])
const refusedLine = computed(() => {
  const key = game.errorKey.value
  const current = state.value
  if (!game.penalised.value || !key || !current) return null
  const reason = t(`activities.game.refused.${REFUSED_KEYS.has(key) ? key : 'generic'}`)
  const penalty = [...current.recent_moves].reverse().find((m) => m.penalty && m.seat === current.my_seat)
  const outcome = penalty?.kind === 'pass' ? t('activities.game.refusedPassed') : t('activities.game.refusedDrew')
  return `${reason} ${outcome}`
})

const namesBySeat = computed<Record<number, string>>(() =>
  Object.fromEntries((state.value?.seats ?? []).map((s) => [s.seat, seatName(s.seat, s.subject_id)])),
)

const unit = computed(() => state.value?.rules.unit ?? 'component')

/** What each committed set forms, keyed as the engine compares sets. A staged set
 *  shows a form only while it is still exactly a committed set, so arranging never
 *  reveals whether a new set is valid. */
const committedForms = computed(() => {
  const current = state.value
  const forms = new Map<string, readonly string[]>()
  current?.table.forEach((set, index) => {
    forms.set(setKey(set.map((tile) => tile.id), current.rules.unit), current.table_forms[index] ?? [])
  })
  return forms
})

function setTiles(ids: readonly number[]): SetTile[] {
  return ids.map((id) => ({ id, face: face(id) }))
}

const othersStaging = computed(() => {
  const staged = game.othersStaging.value
  const current = state.value
  if (!staged || !current) return null
  const holder = current.seats.find((s) => s.seat === staged.seat)
  return {
    name: holder ? seatName(holder.seat, holder.subject_id) : t('activities.game.playerFallback', { n: staged.seat + 1 }),
    sets: staged.sets.map((set) => set.map((tile) => ({ id: tile.id, face: tile.value }))),
    loose: staged.loose,
  }
})

const finishedLine = computed(() => {
  const current = state.value
  if (!current || current.status !== 'finished') return null
  return t(`activities.game.finished.${current.end_reason ?? 'ended'}`)
})

function tileLabel(id: number): string {
  return t('activities.game.selectTile', { face: face(id) })
}
</script>

<template>
  <section
    class="game-board"
    :aria-label="t('activities.game.board')"
  >
    <header
      v-if="showHeader"
      class="game-board__header"
    >
      <h2 class="game-board__title">
        {{ t('activities.game.board') }}
      </h2>
      <SButton
        variant="ghost"
        size="sm"
        icon-only
        :aria-label="t('activities.game.close')"
        data-testid="game-close"
        @click="$emit('close')"
      >
        <XMarkIcon
          class="game-board__icon"
          aria-hidden="true"
        />
      </SButton>
    </header>

    <div
      v-if="game.loading.value && !state"
      class="game-board__center"
    >
      <SLoadingSpinner />
      <span>{{ t('activities.game.loading') }}</span>
    </div>

    <div
      v-else-if="game.loadFailed.value"
      class="game-board__center"
      role="alert"
    >
      <span>{{ t('activities.game.loadFailed') }}</span>
      <SButton
        variant="secondary"
        data-testid="game-retry"
        @click="game.reload()"
      >
        {{ t('activities.game.retry') }}
      </SButton>
    </div>

    <div
      v-else-if="state"
      class="game-board__body"
    >
      <!-- Status: whose turn, the clock, and the rules in force. -->
      <div class="game-board__status">
        <p
          v-if="turnLine"
          class="game-board__turn"
          :class="{ 'game-board__turn--mine': game.myTurn.value }"
          data-testid="game-turn"
        >
          {{ turnLine }}
        </p>
        <p
          v-if="clockLine"
          class="game-board__clock"
          :class="{ 'game-board__clock--low': (game.secondsLeft.value ?? 99) <= 10 }"
          role="timer"
          data-testid="game-clock"
        >
          {{ clockLine }}
        </p>
        <p
          v-if="finishedLine"
          class="game-board__finished"
          role="status"
          data-testid="game-finished"
        >
          {{ finishedLine }}
        </p>
      </div>
      <p class="game-board__facts">
        {{ state.pile_count > 0 ? t('activities.game.pile', { count: state.pile_count }) : t('activities.game.pileEmpty') }}
        <span aria-hidden="true">&middot;</span>
        {{ dismantleLine }}
        <span aria-hidden="true">&middot;</span>
        {{ t('activities.game.ruleMinSet', { n: state.rules.min_set_size }) }}
        <span aria-hidden="true">&middot;</span>
        {{ state.rules.unit === 'component' ? t('activities.game.unitComponent') : t('activities.game.unitCharacter') }}
      </p>
      <p
        v-if="!game.seated.value"
        class="game-board__watching"
        data-testid="game-watching"
      >
        {{ t('activities.game.watching') }}
      </p>

      <GameSummary
        v-if="state.summary"
        :summary="state.summary"
      />
      <GameHelp :rules="state.rules" />

      <p
        v-if="refusedLine"
        class="game-board__error"
        role="alert"
        data-testid="game-refused"
      >
        {{ refusedLine }}
      </p>
      <p
        v-else-if="game.errorKey.value"
        class="game-board__error"
        role="alert"
        data-testid="game-error"
      >
        {{ t(`activities.game.error.${game.errorKey.value}`) }}
      </p>
      <p
        v-else-if="game.refreshedNotice.value"
        class="game-board__notice"
        role="status"
        data-testid="game-refreshed"
      >
        {{ t('activities.game.refreshed') }}
      </p>

      <!-- The shared table. -->
      <section class="game-board__zone">
        <h3 class="game-board__zone-title">
          {{ t('activities.game.table') }}
        </h3>
        <p
          v-if="!game.staging.value && state.table.length === 0"
          class="game-board__empty"
        >
          {{ t('activities.game.tableEmpty') }}
        </p>
        <!-- A seated viewer sees their working arrangement; anyone else sees the
             table the server holds. -->
        <ul
          v-if="game.staging.value"
          class="game-board__sets"
        >
          <GameSetRow
            v-for="(ids, index) in game.staging.value.sets"
            :key="index"
            :index="index"
            :tiles="setTiles(ids)"
            :forms="committedForms.get(setKey(ids, unit)) ?? null"
            :selected="selected"
            :editable="game.canArrange.value"
            :reorderable="unit === 'character'"
            :bad="game.badSetIndex.value === index"
            :can-add="!nothingSelected"
            @toggle="game.select($event)"
            @add="game.addToSet(index)"
            @take-apart="game.takeApartSet(index)"
            @move="(from, to) => game.moveInSet(index, from, to)"
          />
        </ul>
        <ul
          v-else
          class="game-board__sets"
        >
          <GameSetRow
            v-for="(tiles, index) in state.table"
            :key="index"
            :index="index"
            :tiles="tiles.map((tile) => ({ id: tile.id, face: tile.value }))"
            :forms="state.table_forms[index] ?? null"
          />
        </ul>
      </section>

      <!-- The arrangement the player on turn is building, read only: not yet played,
           so nothing here says whether it is valid. -->
      <section
        v-if="othersStaging"
        class="game-board__zone game-board__zone--staged"
        data-testid="game-others-staging"
      >
        <h3 class="game-board__zone-title">
          {{ t('activities.game.othersStaging', { name: othersStaging.name }) }}
        </h3>
        <ul class="game-board__sets">
          <GameSetRow
            v-for="(tiles, index) in othersStaging.sets"
            :key="index"
            :index="index"
            :tiles="tiles"
          />
        </ul>
        <div
          v-if="othersStaging.loose.length > 0"
          class="game-board__tiles"
        >
          <span class="game-board__empty">{{ t('activities.game.othersLoose') }}</span>
          <span
            v-for="tile in othersStaging.loose"
            :key="tile.id"
            class="game-board__plain-tile"
          >{{ tile.value }}</span>
        </div>
      </section>

      <!-- Table tiles taken out of a set that have not been placed again. -->
      <section
        v-if="game.staging.value && game.staging.value.loose.length > 0"
        class="game-board__zone"
        data-testid="game-loose"
      >
        <h3 class="game-board__zone-title">
          {{ t('activities.game.loose') }}
        </h3>
        <div class="game-board__tiles">
          <GameTileButton
            v-for="id in game.staging.value.loose"
            :key="id"
            :face="face(id)"
            :label="tileLabel(id)"
            :selected="selected.has(id)"
            :disabled="!game.canArrange.value"
            @toggle="game.select(id)"
          />
        </div>
      </section>

      <!-- The viewer's own tiles. -->
      <section
        v-if="game.staging.value"
        class="game-board__zone"
      >
        <h3 class="game-board__zone-title">
          {{ t('activities.game.rack') }}
        </h3>
        <p
          v-if="game.staging.value.rack.length === 0"
          class="game-board__empty"
        >
          {{ t('activities.game.rackEmpty') }}
        </p>
        <div
          v-else
          class="game-board__tiles"
          data-testid="game-rack"
        >
          <GameTileButton
            v-for="id in game.staging.value.rack"
            :key="id"
            :face="face(id)"
            :label="tileLabel(id)"
            :selected="selected.has(id)"
            :disabled="!game.canArrange.value"
            @toggle="game.select(id)"
          />
        </div>
      </section>

      <div
        v-if="game.seated.value"
        class="game-board__actions"
      >
        <SButton
          :disabled="!game.canArrange.value || nothingSelected"
          data-testid="game-new-set"
          @click="game.newSet()"
        >
          {{ t('activities.game.newSet') }}
        </SButton>
        <SButton
          :disabled="!game.canArrange.value || nothingSelected"
          data-testid="game-return"
          @click="game.returnToHand()"
        >
          {{ t('activities.game.returnSelected') }}
        </SButton>
        <SButton
          variant="ghost"
          :disabled="!game.canArrange.value || !game.changed.value"
          data-testid="game-reset"
          @click="game.resetTurn()"
        >
          {{ t('activities.game.reset') }}
        </SButton>
        <SButton
          variant="primary"
          :loading="game.pending.value"
          :disabled="!game.canPlay.value"
          data-testid="game-play"
          @click="game.play()"
        >
          {{ t('activities.game.play') }}
        </SButton>
        <SButton
          :loading="game.pending.value"
          :disabled="!game.canArrange.value"
          data-testid="game-draw"
          @click="game.draw()"
        >
          {{ state.pile_count > 0 ? t('activities.game.draw') : t('activities.game.pass') }}
        </SButton>
      </div>
      <p
        v-if="game.myTurn.value && hintLine && game.changed.value"
        class="game-board__hint"
        data-testid="game-hint"
      >
        {{ hintLine }}
      </p>
      <p
        v-if="takenApartLine"
        class="game-board__hint"
        data-testid="game-taken-apart"
      >
        {{ takenApartLine }}
      </p>
      <p
        v-if="game.myTurn.value"
        class="game-board__penalty-warning"
        data-testid="game-penalty-warning"
      >
        {{ t('activities.game.penaltyWarning') }}
      </p>

      <!-- Who holds how many tiles: counts only. -->
      <section class="game-board__zone">
        <h3 class="game-board__zone-title">
          {{ t('activities.game.players') }}
        </h3>
        <ul class="game-board__seats">
          <li
            v-for="seat in state.seats"
            :key="seat.seat"
            class="game-board__seat"
            :class="{ 'game-board__seat--turn': state.status === 'active' && seat.seat === state.seat }"
            :aria-current="state.status === 'active' && seat.seat === state.seat ? 'true' : undefined"
          >
            {{ t('activities.game.seatCount', { name: seatName(seat.seat, seat.subject_id), count: seat.rack_count }) }}
          </li>
        </ul>
      </section>

      <GameMoveLog
        :moves="state.recent_moves"
        :names="namesBySeat"
        :unit="state.rules.unit"
      />
    </div>
  </section>
</template>

<style scoped>
.game-board {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--color-surface);
}
.game-board__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--color-border);
  flex-shrink: 0;
}
.game-board__title {
  margin: 0;
  font-size: var(--font-size-md);
  font-weight: var(--weight-semibold);
}
.game-board__icon {
  width: 1.25rem;
  height: 1.25rem;
}
.game-board__center {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
  padding: var(--space-6);
  color: var(--color-muted);
}
.game-board__body {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3);
  overflow-y: auto;
  min-height: 0;
}
.game-board__status {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--space-3);
}
.game-board__turn {
  margin: 0;
  font-weight: var(--weight-semibold);
}
.game-board__turn--mine {
  color: var(--color-accent);
}
.game-board__clock {
  margin: 0;
  font-variant-numeric: tabular-nums;
  color: var(--color-muted);
}
.game-board__clock--low {
  color: var(--color-danger-on);
  font-weight: var(--weight-semibold);
}
.game-board__finished {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  background: var(--color-info-tint);
  color: var(--color-info-on);
  border-radius: var(--radius-md);
  flex-basis: 100%;
}
.game-board__facts,
.game-board__watching,
.game-board__hint,
.game-board__empty {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.game-board__penalty-warning {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-warning-on);
}
.game-board__zone--staged {
  padding: var(--space-2);
  border: 1px dashed var(--color-border-strong);
  border-radius: var(--radius-lg);
}
.game-board__error {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-danger-on);
}
.game-board__notice {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-warning-on);
}
.game-board__zone {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.game-board__zone-title {
  margin: 0;
  font-size: var(--font-size-sm);
  font-weight: var(--weight-semibold);
  color: var(--color-muted);
}
.game-board__sets,
.game-board__seats {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.game-board__tiles {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-1);
}
.game-board__plain-tile {
  min-width: 2.75rem;
  height: 2.75rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--color-border-strong);
  border-radius: var(--radius-md);
  background: var(--color-bg);
  font-size: var(--font-size-xl);
}
.game-board__actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}
.game-board__seat {
  font-size: var(--font-size-sm);
  padding: var(--space-1) var(--space-2);
  border-radius: var(--radius-md);
}
.game-board__seat--turn {
  background: var(--color-info-tint);
  color: var(--color-info-on);
  font-weight: var(--weight-semibold);
}
</style>
