<script setup lang="ts">
// One tile, as a toggle. A real button, so the keyboard needs nothing built for it:
// Tab reaches it, Enter and Space toggle it, and a screen reader hears its state.
defineProps<{
  face: string
  /** The accessible name, which says what the tile is rather than only showing it. */
  label: string
  selected: boolean
  disabled: boolean
}>()

defineEmits<{ toggle: [] }>()
</script>

<template>
  <button
    type="button"
    class="game-tile"
    :class="{ 'game-tile--selected': selected }"
    :aria-pressed="selected"
    :aria-label="label"
    :disabled="disabled"
    @click="$emit('toggle')"
  >
    <span
      class="game-tile__face"
      aria-hidden="true"
    >{{ face }}</span>
  </button>
</template>

<style scoped>
.game-tile {
  /* A touch target, and large enough to read a stroke-dense character. */
  min-width: 2.75rem;
  height: 2.75rem;
  padding: 0 var(--space-2);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--color-bg);
  color: var(--color-fg);
  border: 1px solid var(--color-border-strong);
  border-radius: var(--radius-md);
  cursor: pointer;
  font: inherit;
}
.game-tile__face {
  font-size: var(--font-size-xl);
  line-height: var(--line-none);
  white-space: nowrap;
}
.game-tile:hover:not(:disabled) {
  background: var(--color-surface-hover);
}
.game-tile:focus-visible {
  outline: 2px solid var(--color-accent);
  outline-offset: 2px;
}
/* Selection is carried by the border weight and a fill as well as the colour, so it
   does not depend on telling two blues apart. */
.game-tile--selected {
  border-width: 2px;
  border-color: var(--color-accent);
  background: var(--color-info-tint);
  color: var(--color-info-on);
}
.game-tile:disabled {
  cursor: default;
  opacity: 0.7;
}
</style>
