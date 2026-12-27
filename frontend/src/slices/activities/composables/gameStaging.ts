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

/** How the two components of a character sit: side by side, or stacked. */
export type Structure = 'lr' | 'tb'

export interface Staging {
  /** Tiles still in hand. */
  readonly rack: readonly number[]
  /** The proposed table, one array of tile ids per set. */
  readonly sets: readonly (readonly number[])[]
  /** Parallel to `sets`. Kept for every set and sent only when the game judges
   *  placement ([R30.55]), so a set keeps its structure while tiles move in and out. */
  readonly structures: readonly Structure[]
  /** Table tiles taken out of a set and not yet placed. */
  readonly loose: readonly number[]
  /** Tiles the player has picked, wherever they are. */
  readonly selected: readonly number[]
  /** The ids that began this turn in the player's hand; any other tile is the table's. */
  readonly mine: readonly number[]
}

/** A new set starts side by side, the shape of most characters. */
export const DEFAULT_STRUCTURE: Structure = 'lr'

export function stage(
  table: readonly (readonly number[])[],
  rack: readonly number[],
  structures: readonly (Structure | null | undefined)[] = [],
): Staging {
  return {
    rack: [...rack],
    sets: table.map((set) => [...set]),
    structures: table.map((_, i) => structures[i] ?? DEFAULT_STRUCTURE),
    loose: [],
    selected: [],
    mine: [...rack],
  }
}

function without(ids: readonly number[], drop: ReadonlySet<number>): number[] {
  return ids.filter((id) => !drop.has(id))
}

/** Drop emptied sets, and their structures with them. */
function tidy(
  sets: readonly (readonly number[])[],
  structures: readonly Structure[],
): { sets: number[][]; structures: Structure[] } {
  const kept = sets
    .map((set, i) => ({ set, structure: structures[i] ?? DEFAULT_STRUCTURE }))
    .filter((x) => x.set.length > 0)
  return { sets: kept.map((x) => [...x.set]), structures: kept.map((x) => x.structure) }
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
    ...tidy([...lifted.sets, [...s.selected]], [...s.structures, DEFAULT_STRUCTURE]),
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
  return { ...s, rack: lifted.rack, loose: lifted.loose, ...tidy(sets, s.structures), selected: [] }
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
    ...tidy(
      s.sets.filter((_, i) => i !== index),
      s.structures.filter((_, i) => i !== index),
    ),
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
    ...tidy(lifted.sets, s.structures),
    selected: [],
  }
}

/** Set the structure of the set at `index`. */
export function setStructure(s: Staging, index: number, structure: Structure): Staging {
  if (!s.sets[index] || s.structures[index] === structure) return s
  return { ...s, structures: s.structures.map((x, i) => (i === index ? structure : x)) }
}

/** Move the tile at `from` to `to` within the set at `index`: a word, and a component
 *  set whose placement is judged, read in order. */
export function moveWithinSet(s: Staging, index: number, from: number, to: number): Staging {
  const set = s.sets[index]
  if (!set || from === to || from < 0 || to < 0 || from >= set.length || to >= set.length) return s
  const reordered = [...set]
  const [tile] = reordered.splice(from, 1)
  reordered.splice(to, 0, tile!)
  return { ...s, sets: s.sets.map((x, i) => (i === index ? reordered : [...x])), selected: [] }
}

export type TileUnit = 'component' | 'character'

/** A set's identity as the engine compares it for taking sets apart: a component set
 *  is unordered, a word is not. Restructuring a placed set never takes it apart. */
export function setKey(set: readonly number[], unit: TileUnit): string {
  return (unit === 'component' ? [...set].sort((a, b) => a - b) : [...set]).join(',')
}

/** Whether a set of this size takes a structure in a game that judges placement. */
export function takesStructure(set: readonly number[]): boolean {
  return set.length === 2
}

/** A set as it would be played: in a game that judges placement, its order and, for a
 *  pair, its structure are part of what it forms. */
export function placedKey(
  set: readonly number[],
  structure: Structure | null | undefined,
  unit: TileUnit,
  placement: boolean,
): string {
  if (!placement) return setKey(set, unit)
  return `${takesStructure(set) ? (structure ?? DEFAULT_STRUCTURE) : '-'}:${set.join(',')}`
}

/** How many sets of the server's table the staged table no longer holds as they were.
 *  Reordering a word on the table counts, as it does on the server. */
export function takenApart(s: Staging, serverTable: readonly (readonly number[])[], unit: TileUnit): number {
  const staged = new Set(s.sets.map((set) => setKey(set, unit)))
  return serverTable.filter((set) => !staged.has(setKey(set, unit))).length
}

/** How many of the player's own tiles are on the staged table. */
export function playedFromRack(s: Staging): number {
  const mine = new Set(s.mine)
  return s.sets.reduce((total, set) => total + set.filter((id) => mine.has(id)).length, 0)
}

/** Whether the staged table differs from the one the server holds. Set order never
 *  matters; tile order matters within a word, and order and structure within a set
 *  whose placement is judged, as they do on the server. */
export function isChanged(
  s: Staging,
  serverTable: readonly (readonly number[])[],
  unit: TileUnit,
  placement = false,
  serverStructures: readonly (Structure | null)[] = [],
): boolean {
  if (s.loose.length > 0 || s.rack.length !== s.mine.length) return true
  const key = (sets: readonly (readonly number[])[], structures: readonly (Structure | null)[]): string =>
    sets
      .map((set, i) => placedKey(set, structures[i], unit, placement))
      .sort()
      .join('|')
  return key(s.sets, s.structures) !== key(serverTable, serverStructures)
}

export interface PlayLimits {
  minSetSize: number
  /** Sets one turn may take apart; absent or null when only the round limit applies. */
  maxTakenApart?: number | null
  /** Sets this arrangement takes apart, from `takenApart`. */
  takenApart?: number
}

export type Blocker = 'loose' | 'nothing-played' | 'set-too-small' | 'dismantle-limit'

/** Why the staged table cannot be sent yet, or null when it can. A hint, not the rule.
 *  A refused play costs the turn, so what can be checked here is checked here. */
export function blocker(s: Staging, limits: PlayLimits): Blocker | null {
  if (s.loose.length > 0) return 'loose'
  if (playedFromRack(s) === 0) return 'nothing-played'
  if (s.sets.some((set) => set.length < limits.minSetSize)) return 'set-too-small'
  const max = limits.maxTakenApart
  if (max != null && (limits.takenApart ?? 0) > max) return 'dismantle-limit'
  return null
}

export function canSubmit(s: Staging, limits: PlayLimits): boolean {
  return blocker(s, limits) === null
}

export function toProposal(s: Staging): number[][] {
  return s.sets.map((set) => [...set])
}

/** The structures to send with `toProposal`: one per set when the game judges
 *  placement (null for a set that takes none), and none otherwise. */
export function toStructures(s: Staging, placement: boolean): (Structure | null)[] {
  if (!placement) return []
  return s.sets.map((set, i) => (takesStructure(set) ? (s.structures[i] ?? DEFAULT_STRUCTURE) : null))
}
