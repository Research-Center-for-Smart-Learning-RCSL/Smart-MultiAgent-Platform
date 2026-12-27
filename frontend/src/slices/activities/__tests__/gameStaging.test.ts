// The staging rules: where a tile may go while a turn is being built ([R30.51]).
//
// The property that matters most is conservation. A play is the whole table, so a
// staging that ever lost or duplicated a tile would send a play the server rejects
// (or, worse, one it accepts with a tile missing from the player's hand), and no
// single hand-written case would notice. The randomized walk below applies every
// operation in arbitrary order and checks the multiset of tiles after each step.

import { describe, expect, it } from 'vitest'
import {
  addSelectedToSet,
  blocker,
  canSubmit,
  clearSelection,
  isChanged,
  moveWithinSet,
  newSetFromSelected,
  playedFromRack,
  returnSelected,
  setStructure,
  stage,
  takeApart,
  takenApart,
  toggleSelected,
  toProposal,
  toStructures,
  type Staging,
} from '../composables/gameStaging'

// Hand 1..4; the table already holds {10,11,12} and {20,21}.
const TABLE = [
  [10, 11, 12],
  [20, 21],
]
const RACK = [1, 2, 3, 4]

function selectAll(s: Staging, ...ids: number[]): Staging {
  return ids.reduce(toggleSelected, s)
}

function everyTile(s: Staging): number[] {
  return [...s.rack, ...s.loose, ...s.sets.flat()].sort((a, b) => a - b)
}

describe('stage', () => {
  it('copies the server arrangement so later edits cannot reach it', () => {
    const s = stage(TABLE, RACK)
    expect(s.sets).toEqual(TABLE)
    expect(s.rack).toEqual(RACK)
    expect(s.sets[0]).not.toBe(TABLE[0])
    expect(s.loose).toEqual([])
    expect(s.mine).toEqual(RACK)
  })
})

describe('selection', () => {
  it('toggles a tile wherever it is', () => {
    let s = stage(TABLE, RACK)
    s = toggleSelected(s, 2)
    s = toggleSelected(s, 11)
    expect(s.selected).toEqual([2, 11])
    expect(toggleSelected(s, 2).selected).toEqual([11])
  })

  it('ignores an id that is not in this game', () => {
    const s = stage(TABLE, RACK)
    expect(toggleSelected(s, 999)).toBe(s)
  })

  it('clears', () => {
    expect(clearSelection(selectAll(stage(TABLE, RACK), 1, 2)).selected).toEqual([])
  })
})

describe('newSetFromSelected', () => {
  it('moves hand tiles into a new set in the order picked', () => {
    const s = newSetFromSelected(selectAll(stage(TABLE, RACK), 3, 1))
    expect(s.sets).toEqual([...TABLE, [3, 1]])
    expect(s.rack).toEqual([2, 4])
    expect(s.selected).toEqual([])
  })

  it('takes a table tile out of its set and drops a set it empties', () => {
    const s = newSetFromSelected(selectAll(stage(TABLE, RACK), 20, 21, 1))
    expect(s.sets).toEqual([[10, 11, 12], [20, 21, 1]])
    const lone = newSetFromSelected(selectAll(stage([[5], [6, 7]], [1]), 5, 1))
    expect(lone.sets).toEqual([[6, 7], [5, 1]])
  })

  it('does nothing with an empty selection', () => {
    const s = stage(TABLE, RACK)
    expect(newSetFromSelected(s)).toBe(s)
  })
})

describe('addSelectedToSet', () => {
  it('adds hand tiles to an existing set', () => {
    const s = addSelectedToSet(selectAll(stage(TABLE, RACK), 1), 1)
    expect(s.sets).toEqual([[10, 11, 12], [20, 21, 1]])
    expect(s.rack).toEqual([2, 3, 4])
  })

  it('lands in the right set when moving the last tile out of an earlier one empties it', () => {
    const s = addSelectedToSet(selectAll(stage([[5], [6, 7]], [1]), 5), 1)
    expect(s.sets).toEqual([[6, 7, 5]])
  })

  it('leaves a tile that is already in the target where it is', () => {
    const s = addSelectedToSet(selectAll(stage(TABLE, RACK), 20), 1)
    expect(s.sets).toEqual(TABLE)
    expect(s.selected).toEqual([])
  })

  it('ignores an index with no set', () => {
    const s = selectAll(stage(TABLE, RACK), 1)
    expect(addSelectedToSet(s, 7)).toBe(s)
  })
})

describe('takeApart', () => {
  it('returns the player’s own tiles to hand and leaves the table’s loose', () => {
    let s = addSelectedToSet(selectAll(stage(TABLE, RACK), 1), 1)
    s = takeApart(s, 1)
    expect(s.sets).toEqual([[10, 11, 12]])
    expect(s.rack).toEqual([2, 3, 4, 1])
    expect(s.loose).toEqual([20, 21])
  })

  it('ignores an index with no set', () => {
    const s = stage(TABLE, RACK)
    expect(takeApart(s, 9)).toBe(s)
  })
})

describe('returnSelected', () => {
  it('sends a tile of the player back to hand and a table tile to the loose pile', () => {
    let s = addSelectedToSet(selectAll(stage(TABLE, RACK), 1), 0)
    s = returnSelected(selectAll(s, 1, 12))
    expect(s.rack).toContain(1)
    expect(s.loose).toEqual([12])
    expect(s.sets).toEqual([[10, 11], [20, 21]])
  })
})

describe('what a play needs', () => {
  const limits = { minSetSize: 2 }

  it('counts only the player’s own tiles that reached the table', () => {
    const s = addSelectedToSet(selectAll(stage(TABLE, RACK), 1, 2), 0)
    expect(playedFromRack(s)).toBe(2)
    expect(playedFromRack(stage(TABLE, RACK))).toBe(0)
  })

  it('names the first thing in the way, in a fixed order', () => {
    const fresh = stage(TABLE, RACK)
    expect(blocker(fresh, limits)).toBe('nothing-played')
    const loose = takeApart(fresh, 0)
    expect(blocker(loose, limits)).toBe('loose')
    const small = newSetFromSelected(selectAll(fresh, 1))
    expect(blocker(small, limits)).toBe('set-too-small')
    const ok = addSelectedToSet(selectAll(fresh, 1), 1)
    expect(blocker(ok, limits)).toBeNull()
    expect(canSubmit(ok, limits)).toBe(true)
    expect(canSubmit(fresh, limits)).toBe(false)
  })

  it('sends the sets and nothing else', () => {
    const s = addSelectedToSet(selectAll(stage(TABLE, RACK), 1), 1)
    expect(toProposal(s)).toEqual([[10, 11, 12], [20, 21, 1]])
    expect(toProposal(s)[0]).not.toBe(s.sets[0])
  })

  it('tells a changed table from the server’s regardless of order', () => {
    const fresh = stage(TABLE, RACK)
    expect(isChanged(fresh, TABLE, 'component')).toBe(false)
    expect(isChanged(stage([[12, 10, 11], [21, 20]].reverse(), RACK), TABLE, 'component')).toBe(false)
    expect(isChanged(addSelectedToSet(selectAll(fresh, 1), 1), TABLE, 'component')).toBe(true)
    expect(isChanged(takeApart(fresh, 0), TABLE, 'component')).toBe(true)
  })

  it('reads a reordered word as a change, and reordered parts of a character as none', () => {
    const swapped = moveWithinSet(stage(TABLE, RACK), 1, 0, 1)
    expect(isChanged(swapped, TABLE, 'character')).toBe(true)
    expect(isChanged(swapped, TABLE, 'component')).toBe(false)
  })
})

describe('phase 2: reordering and the per-turn limit', () => {
  it('moves a tile within one set and leaves the others alone', () => {
    const s = moveWithinSet(stage(TABLE, RACK), 0, 0, 2)
    expect(s.sets).toEqual([[11, 12, 10], [20, 21]])
    expect(moveWithinSet(s, 0, 0, 9)).toBe(s)
    expect(moveWithinSet(s, 5, 0, 1)).toBe(s)
  })

  it('counts a set taken apart once, however its tiles were moved', () => {
    const fresh = stage(TABLE, RACK)
    expect(takenApart(fresh, TABLE, 'component')).toBe(0)
    const extended = addSelectedToSet(selectAll(fresh, 1), 1)
    expect(takenApart(extended, TABLE, 'component')).toBe(1)
    const both = addSelectedToSet(selectAll(takeApart(fresh, 1), 20, 21, 1), 0)
    expect(takenApart(both, TABLE, 'component')).toBe(2)
  })

  it('reads a reordered word as taken apart and a reordered component set as not', () => {
    const swapped = moveWithinSet(stage(TABLE, RACK), 1, 0, 1)
    expect(takenApart(swapped, TABLE, 'component')).toBe(0)
    expect(takenApart(swapped, TABLE, 'character')).toBe(1)
  })

  it('names the per-turn limit last, only when one is set', () => {
    const ok = addSelectedToSet(selectAll(stage(TABLE, RACK), 1), 1)
    expect(blocker(ok, { minSetSize: 2, maxTakenApart: 1, takenApart: 1 })).toBeNull()
    expect(blocker(ok, { minSetSize: 2, maxTakenApart: 0, takenApart: 1 })).toBe('dismantle-limit')
    expect(blocker(ok, { minSetSize: 2, maxTakenApart: null, takenApart: 9 })).toBeNull()
  })
})

describe('conservation', () => {
  it('never loses or duplicates a tile across any sequence of operations', () => {
    // A small seeded generator, so a failure is reproducible from the seed.
    let seed = 20261214
    const next = (n: number): number => {
      seed = (seed * 1664525 + 1013904223) % 4294967296
      return seed % n
    }
    const all = everyTile(stage(TABLE, RACK))
    for (let run = 0; run < 200; run++) {
      let s = stage(TABLE, RACK)
      for (let step = 0; step < 25; step++) {
        const op = next(7)
        if (op === 0) s = toggleSelected(s, all[next(all.length)]!)
        else if (op === 1) s = newSetFromSelected(s)
        else if (op === 2) s = addSelectedToSet(s, next(Math.max(1, s.sets.length)))
        else if (op === 3) s = takeApart(s, next(Math.max(1, s.sets.length)))
        else if (op === 4) s = returnSelected(s)
        else if (op === 5) s = setStructure(s, next(Math.max(1, s.sets.length)), next(2) === 0 ? 'lr' : 'tb')
        else s = clearSelection(s)
        expect(everyTile(s), `seed run ${run} step ${step}`).toEqual(all)
        expect(s.sets.every((set) => set.length > 0)).toBe(true)
        // Structures are parallel to sets, or the play would pair a set with another's.
        expect(s.structures, `seed run ${run} step ${step}`).toHaveLength(s.sets.length)
      }
    }
  })
})

describe('placement ([R30.55])', () => {
  // The table holds {10,11,12} with no structure and the pair {20,21} stacked.
  const placed = (): Staging => stage(TABLE, RACK, [null, 'tb'])

  it('keeps the table structures and starts every other set side by side', () => {
    expect(placed().structures).toEqual(['lr', 'tb'])
    expect(stage(TABLE, RACK).structures).toEqual(['lr', 'lr'])
    const grown = newSetFromSelected(selectAll(placed(), 1, 2))
    expect(grown.structures).toEqual(['lr', 'tb', 'lr'])
  })

  it('moves a structure with its set when another set is taken apart or emptied', () => {
    const apart = takeApart(placed(), 0)
    expect(apart.sets).toEqual([[20, 21]])
    expect(apart.structures).toEqual(['tb'])

    const emptied = returnSelected(selectAll(placed(), 10, 11, 12))
    expect(emptied.sets).toEqual([[20, 21]])
    expect(emptied.structures).toEqual(['tb'])
  })

  it('switches one set and leaves the rest', () => {
    const s = setStructure(placed(), 1, 'lr')
    expect(s.structures).toEqual(['lr', 'lr'])
    expect(setStructure(s, 1, 'lr')).toBe(s)
    expect(setStructure(s, 5, 'tb')).toBe(s)
  })

  it('counts a switch or a reorder as a change only when placement is judged', () => {
    const server = [null, 'tb'] as const
    const switched = setStructure(placed(), 1, 'lr')
    expect(isChanged(switched, TABLE, 'component', true, [...server])).toBe(true)
    expect(isChanged(switched, TABLE, 'component', false, [...server])).toBe(false)

    const reordered = moveWithinSet(placed(), 0, 0, 2)
    expect(isChanged(reordered, TABLE, 'component', true, [...server])).toBe(true)
    expect(isChanged(reordered, TABLE, 'component', false, [...server])).toBe(false)

    expect(isChanged(placed(), TABLE, 'component', true, [...server])).toBe(false)
  })

  it('never counts a switch or a reorder as taking a set apart', () => {
    const s = moveWithinSet(setStructure(placed(), 1, 'lr'), 0, 0, 2)
    expect(takenApart(s, TABLE, 'component')).toBe(0)
  })

  it('sends a structure for each pair, null for a longer set, and nothing when placement is off', () => {
    expect(toStructures(placed(), true)).toEqual([null, 'tb'])
    expect(toStructures(placed(), false)).toEqual([])
    expect(toProposal(placed())).toEqual(TABLE)
  })
})
