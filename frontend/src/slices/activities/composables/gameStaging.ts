// The player's unsent arrangement for one turn ([R30.51]).
//
// A play is the WHOLE next table, so the board needs somewhere to hold a half-built
// one. These are pure functions over a plain value so the rules of moving tiles are
// testable without a component, and so the component only ever renders a state this
// module produced.
//
// Three places a tile can be, and one rule that makes the third necessary: a tile
// already on the table may be rearranged but never taken back into the hand, so a
// set taken apart leaves its table tiles "loose" until they are placed in a set
// again. A staged table with a loose tile is not a play, and `canSubmit` says so.
//
// This is a convenience for the player and not a second rule engine. The server
// re-checks everything against the lexicon and the limits, so a draw of the line
// here (for example the minimum set size) only spares a request that would fail.

export interface Staging {
  /** Tiles still in hand. */
  readonly rack: readonly number[]
  /** The proposed table, one array of tile ids per set. */
  readonly sets: readonly (readonly number[])[]
  /** Table tiles taken out of a set and not yet placed. */
  readonly loose: readonly number[]
  /** Tiles the player has picked, wherever they are. */
  readonly selected: readonly number[]
  /** The ids that began this turn in the player's hand; any other tile is the table's. */
  readonly mine: readonly number[]
}

export function stage(table: readonly (readonly number[])[], rack: readonly number[]): Staging {
  return {
    rack: [...rack],
    sets: table.map((set) => [...set]),
    loose: [],
    selected: [],
    mine: [...rack],
  }
}

function without(ids: readonly number[], drop: ReadonlySet<number>): number[] {
  return ids.filter((id) => !drop.has(id))
}

function tidy(sets: readonly (readonly number[])[]): number[][] {
  return sets.filter((set) => set.length > 0).map((set) => [...set])
}

function known(s: Staging, id: number): boolean {
  return s.rack.includes(id) || s.loose.includes(id) || s.sets.some((set) => set.includes(id))
}

export function toggleSelected(s: Staging, id: number): Staging {
  if (!known(s, id)) return s
  return {
    ...s,
    selected: s.selected.includes(id) ? s.selected.filter((x) => x !== id) : [...s.selected, id],
  }
}

export function clearSelection(s: Staging): Staging {
  return s.selected.length === 0 ? s : { ...s, selected: [] }
}

/** Take the selected tiles out of the hand, the loose pile and every set. */
function lift(s: Staging): { rack: number[]; loose: number[]; sets: number[][] } {
  const picked = new Set(s.selected)
  return {
    rack: without(s.rack, picked),
    loose: without(s.loose, picked),
    sets: s.sets.map((set) => without(set, picked)),
  }
}

/** The selected tiles become a new set, in the order they were picked. */
export function newSetFromSelected(s: Staging): Staging {
  if (s.selected.length === 0) return s
  const lifted = lift(s)
  return {
    ...s,
    rack: lifted.rack,
    loose: lifted.loose,
    sets: tidy([...lifted.sets, [...s.selected]]),
    selected: [],
  }
}

/** The selected tiles join the set at `index`. A tile already in it stays where it is. */
export function addSelectedToSet(s: Staging, index: number): Staging {
  const target = s.sets[index]
  if (!target || s.selected.length === 0) return s
  const incoming = s.selected.filter((id) => !target.includes(id))
  if (incoming.length === 0) return clearSelection(s)
  const lifted = lift({ ...s, selected: incoming })
  const sets = lifted.sets.map((set, i) => (i === index ? [...set, ...incoming] : set))
  return { ...s, rack: lifted.rack, loose: lifted.loose, sets: tidy(sets), selected: [] }
}

/** Dissolve a set: the player's own tiles go back to hand, the table's become loose. */
export function takeApart(s: Staging, index: number): Staging {
  const set = s.sets[index]
  if (!set) return s
  const mine = new Set(s.mine)
  return {
    ...s,
    rack: [...s.rack, ...set.filter((id) => mine.has(id))],
    loose: [...s.loose, ...set.filter((id) => !mine.has(id))],
    sets: tidy(s.sets.filter((_, i) => i !== index)),
    selected: [],
  }
}

/** The selected tiles leave their sets: the player's own go back to hand, the table's turn loose. */
export function returnSelected(s: Staging): Staging {
  if (s.selected.length === 0) return s
  const mine = new Set(s.mine)
  const lifted = lift(s)
  const back = s.selected.filter((id) => mine.has(id))
  const loosened = s.selected.filter((id) => !mine.has(id))
  return {
    ...s,
    rack: [...lifted.rack, ...back],
    loose: [...lifted.loose, ...loosened],
    sets: tidy(lifted.sets),
    selected: [],
  }
}

/** How many of the player's own tiles are on the staged table. */
export function playedFromRack(s: Staging): number {
  const mine = new Set(s.mine)
  return s.sets.reduce((total, set) => total + set.filter((id) => mine.has(id)).length, 0)
}

/** Whether the staged table differs from the one the server holds. */
export function isChanged(s: Staging, serverTable: readonly (readonly number[])[]): boolean {
  if (s.loose.length > 0 || s.rack.length !== s.mine.length) return true
  const key = (sets: readonly (readonly number[])[]): string =>
    sets
      .map((set) => [...set].sort((a, b) => a - b).join(','))
      .sort()
      .join('|')
  return key(s.sets) !== key(serverTable)
}

export interface PlayLimits {
  minSetSize: number
}

/** Why the staged table cannot be sent yet, or null when it can. A hint, not the rule. */
export function blocker(s: Staging, limits: PlayLimits): 'loose' | 'nothing-played' | 'set-too-small' | null {
  if (s.loose.length > 0) return 'loose'
  if (playedFromRack(s) === 0) return 'nothing-played'
  if (s.sets.some((set) => set.length < limits.minSetSize)) return 'set-too-small'
  return null
}

export function canSubmit(s: Staging, limits: PlayLimits): boolean {
  return blocker(s, limits) === null
}

export function toProposal(s: Staging): number[][] {
  return s.sets.map((set) => [...set])
}
