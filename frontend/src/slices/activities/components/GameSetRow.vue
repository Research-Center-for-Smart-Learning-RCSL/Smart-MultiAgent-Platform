<script setup lang="ts">
// One set on the table ([R30.56]): its tiles, what it forms once committed, and the
// controls for the player arranging it. `forms` is passed only for a set the server
// has accepted, so a staged set never says whether it is valid before it is sent.
// In a game that judges placement a pair is drawn in its structure, side by side or
// stacked, because that shape is what the set forms ([R30.55]).
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDownIcon, ChevronLeftIcon, ChevronRightIcon, ChevronUpIcon } from '@heroicons/vue/24/outline'
import { SButton } from '@shared/ui'
import { DEFAULT_STRUCTURE, takesStructure, type Structure } from '../composables/gameStaging'
import GameTileButton from './GameTileButton.vue'
import GameTileCopy from './GameTileCopy.vue'

export interface SetTile {
  id: number
  face: string
}

const props = withDefaults(
  defineProps<{
    index: number
    tiles: readonly SetTile[]
    /** What the committed set forms; null for a set that is only staged. */
    forms?: readonly string[] | null
    selected?: ReadonlySet<number>
    /** The viewer is arranging this set on their turn. */
    editable?: boolean
    /** A word reads in order, so its tiles can be moved left and right. */
    reorderable?: boolean
    bad?: boolean
    canAdd?: boolean
    /** The game judges a component set's order and structure. */
    placement?: boolean
    /** The set's structure; used only when `placement` is on and the set is a pair. */
    structure?: Structure | null
  }>(),
  {
    forms: null,
    selected: () => new Set<number>(),
    editable: false,
    reorderable: false,
    bad: false,
    canAdd: false,
    placement: false,
    structure: null,
  },
)

const emit = defineEmits<{
  toggle: [id: number]
  add: []
  takeApart: []
  move: [from: number, to: number]
  restructure: [structure: Structure]
}>()

const { t } = useI18n()

const root = ref<HTMLElement | null>(null)

/** Move a tile and keep keyboard focus on it, so a word can be reordered by
 *  pressing the same arrow again: the moved button is re-rendered, not kept. */
async function move(tileId: number, from: number, to: number, direction: 'left' | 'right'): Promise<void> {
  emit('move', from, to)
  await nextTick()
  const slot = root.value?.querySelector(`[data-tile="${tileId}"]`)
  const back = direction === 'left' ? 'right' : 'left'
  // At an end of the word the arrow pressed is gone; the way back is the next best place.
  const target =
    slot?.querySelector<HTMLElement>(`[data-testid="game-move-${direction}"]`) ??
    slot?.querySelector<HTMLElement>(`[data-testid="game-move-${back}"]`) ??
    slot?.querySelector<HTMLElement>('button.game-tile')
  target?.focus()
}

/** A pair whose structure matters; only a pair has one of the two structures. */
const placed = computed(() => props.placement && takesStructure(props.tiles.map((tile) => tile.id)))
const shape = computed<Structure>(() => props.structure ?? DEFAULT_STRUCTURE)
const stacked = computed(() => placed.value && shape.value === 'tb')

const label = computed(() => {
  const faces = props.tiles.map((tile) => tile.face).join(' ')
  if (!placed.value) return t('activities.game.setContents', { n: props.index + 1, faces })
  const structure = t(shape.value === 'tb' ? 'activities.game.structureTopBottom' : 'activities.game.structureLeftRight')
  return t('activities.game.setContentsPlaced', { n: props.index + 1, faces, structure })
})

function earlierLabel(face: string): string {
  return t(stacked.value ? 'activities.game.moveUp' : 'activities.game.moveLeft', { face })
}
function laterLabel(face: string): string {
  return t(stacked.value ? 'activities.game.moveDown' : 'activities.game.moveRight', { face })
}
const formed = computed(() => (props.forms && props.forms.length > 0 ? props.forms.join(' / ') : null))
</script>

<template>
  <li
    ref="root"
    class="game-set"
    :class="{ 'game-set--bad': bad }"
    :aria-label="label"
    data-testid="game-set"
  >
    <div class="game-set__main">
      <div
        class="game-set__tiles"
        :class="{ 'game-set__tiles--stacked': stacked }"
        data-testid="game-set-tiles"
        :data-structure="placed ? shape : undefined"
      >
        <template v-if="editable">
          <span
            v-for="(tile, position) in tiles"
            :key="tile.id"
            class="game-set__slot"
            :data-tile="tile.id"
          >
            <SButton
              v-if="reorderable && position > 0"
              size="sm"
              variant="ghost"
              icon-only
              class="game-set__arrow"
              :aria-label="earlierLabel(tile.face)"
              data-testid="game-move-left"
              @click="move(tile.id, position, position - 1, 'left')"
            >
              <ChevronUpIcon
                v-if="stacked"
                class="game-set__icon"
                aria-hidden="true"
              />
              <ChevronLeftIcon
                v-else
                class="game-set__icon"
                aria-hidden="true"
              />
            </SButton>
            <GameTileButton
              :face="tile.face"
              :label="t('activities.game.selectTile', { face: tile.face })"
              :selected="selected.has(tile.id)"
              :disabled="false"
              @toggle="$emit('toggle', tile.id)"
            />
            <GameTileCopy :face="tile.face" />
            <SButton
              v-if="reorderable && position < tiles.length - 1"
              size="sm"
              variant="ghost"
              icon-only
              class="game-set__arrow"
              :aria-label="laterLabel(tile.face)"
              data-testid="game-move-right"
              @click="move(tile.id, position, position + 1, 'right')"
            >
              <ChevronDownIcon
                v-if="stacked"
                class="game-set__icon"
                aria-hidden="true"
              />
              <ChevronRightIcon
                v-else
                class="game-set__icon"
                aria-hidden="true"
              />
            </SButton>
          </span>
        </template>
        <template v-else>
          <span
            v-for="tile in tiles"
            :key="tile.id"
            class="game-set__slot"
          >
            <span class="game-set__plain-tile">{{ tile.face }}</span>
            <GameTileCopy :face="tile.face" />
          </span>
        </template>
      </div>
      <p
        v-if="formed"
        class="game-set__formed"
        data-testid="game-set-forms"
      >
        {{ t('activities.game.forms', { text: formed }) }}
      </p>
    </div>
    <div
      v-if="editable"
      class="game-set__actions"
    >
      <div
        v-if="placed"
        class="game-set__structure"
        role="group"
        :aria-label="t('activities.game.structure')"
        data-testid="game-structure"
      >
        <SButton
          size="sm"
          :variant="shape === 'lr' ? 'primary' : 'ghost'"
          :aria-pressed="shape === 'lr'"
          data-testid="game-structure-lr"
          @click="$emit('restructure', 'lr')"
        >
          {{ t('activities.game.structureLeftRight') }}
        </SButton>
        <SButton
          size="sm"
          :variant="shape === 'tb' ? 'primary' : 'ghost'"
          :aria-pressed="shape === 'tb'"
          data-testid="game-structure-tb"
          @click="$emit('restructure', 'tb')"
        >
          {{ t('activities.game.structureTopBottom') }}
        </SButton>
      </div>
      <SButton
        size="sm"
        :disabled="!canAdd"
        data-testid="game-add-to-set"
        @click="$emit('add')"
      >
        {{ t('activities.game.addToSet') }}
      </SButton>
      <SButton
        size="sm"
        variant="ghost"
        data-testid="game-take-apart"
        @click="$emit('takeApart')"
      >
        {{ t('activities.game.takeApart') }}
      </SButton>
    </div>
  </li>
</template>

<style scoped>
.game-set {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: var(--space-2);
  background: var(--color-bg);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
}
/* The set the server blamed is marked by a heavier border as well as a colour. */
.game-set--bad {
  border: 2px solid var(--color-danger);
  background: var(--color-danger-tint);
}
.game-set__main {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
.game-set__tiles {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1);
}
/* A stacked pair reads top to bottom, as the character is written: the tiles sit one
   above the other at the left edge, with their copy and move controls to their right,
   so nothing comes between the two halves of the character. */
.game-set__tiles--stacked {
  flex-direction: column;
  flex-wrap: nowrap;
  align-items: flex-start;
}
.game-set__tiles--stacked .game-set__arrow {
  order: 1;
}
.game-set__slot {
  display: inline-flex;
  align-items: center;
}
.game-set__structure {
  display: inline-flex;
  gap: var(--space-1);
  padding-right: var(--space-1);
  border-right: 1px solid var(--color-border);
}
.game-set__icon {
  width: 1rem;
  height: 1rem;
}
.game-set__formed {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.game-set__actions {
  display: flex;
  gap: var(--space-1);
}
.game-set__plain-tile {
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
</style>
