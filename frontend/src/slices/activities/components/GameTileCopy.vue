<script setup lang="ts">
// Copies one tile's face so a player can paste a component into the chat instead of
// finding a way to type it ([R30.56]). A sibling of the tile rather than a click on
// it, because a tile in the player's own hand already selects on click, and it is
// never a `game-tile`: those are the controls that move tiles, and they are the ones
// disabled out of turn while copying stays available to anyone reading the board.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { CheckIcon, DocumentDuplicateIcon } from '@heroicons/vue/24/outline'
import { useClipboard, useToast } from '@shared/composables'

const props = defineProps<{ face: string }>()

const { t } = useI18n()
const toast = useToast()
const { copied, copy } = useClipboard()

const label = computed(() =>
  t(copied.value ? 'activities.game.copiedTile' : 'activities.game.copyTile', { face: props.face }),
)

async function onCopy(): Promise<void> {
  if (await copy(props.face)) toast.success(t('activities.game.copiedTile', { face: props.face }))
  else toast.error(t('common.copyFailed'))
}
</script>

<template>
  <button
    type="button"
    class="game-tile-copy"
    :aria-label="label"
    :title="label"
    data-testid="game-tile-copy"
    @click="onCopy"
  >
    <CheckIcon
      v-if="copied"
      class="game-tile-copy__icon"
      aria-hidden="true"
    />
    <DocumentDuplicateIcon
      v-else
      class="game-tile-copy__icon"
      aria-hidden="true"
    />
  </button>
</template>

<style scoped>
.game-tile-copy {
  /* Small beside the tile, but still a target a finger can hit. */
  min-width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  color: var(--color-muted);
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  cursor: pointer;
}
.game-tile-copy:hover {
  color: var(--color-fg);
  background: var(--color-surface-hover);
}
.game-tile-copy:focus-visible {
  outline: 2px solid var(--color-accent);
  outline-offset: 1px;
}
.game-tile-copy__icon {
  width: 0.875rem;
  height: 0.875rem;
}
</style>
