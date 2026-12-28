// The board as a participant meets it ([R30.50] to [R30.55], AC-14).
//
// The real English bundle is merged into the shared i18n so assertions read what a
// person reads, including the names and counts a bare key would hide. The api module
// is mocked; each test states what the server answered.

import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@shared/errors'
import { i18n } from '@shared/i18n'
import { buildGameState, renderView } from '../../../../tests/utils'
import en from '../locales/en.json'
import GameBoard from '../components/GameBoard.vue'
import { useActivitiesStore } from '../stores/activities'

const getGameMock = vi.hoisted(() => vi.fn())
const playMock = vi.hoisted(() => vi.fn())
const drawMock = vi.hoisted(() => vi.fn())
const putStagingMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({
  getActivityGame: getGameMock,
  playActivityGame: playMock,
  drawActivityGame: drawMock,
  putActivityGameStaging: putStagingMock,
}))

const ROOM = 'c1'
const NAMES = { u_amy: 'Amy', u_bob: 'Bob', g_cat: 'Cat' }
let mounted: VueWrapper | null = null

async function mountBoard(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  mounted = await renderView(GameBoard, {
    props: { chatroomId: ROOM, activationId: 'act_1', participantNames: NAMES, ...props },
  })
  await flushPromises()
  return mounted
}

function problem(code: string, extra: Record<string, unknown> = {}): ApiError {
  return new ApiError({ type: `https://smap.local/problems/${code}`, title: 'Rule', status: 422, ...extra })
}

/** A tile in the player's hand. Faces repeat across the board (the table holds two
 *  木 and so does the rack), so a lookup by face alone would find the wrong one. */
function rackTile(w: VueWrapper, label: string) {
  const found = w
    .get('[data-testid="game-rack"]')
    .findAll('button.game-tile')
    .find((b) => b.attributes('aria-label') === label)
  if (!found) throw new Error(`no tile in hand labelled ${label}`)
  return found
}

beforeAll(() => {
  i18n.global.locale.value = 'en'
  i18n.global.mergeLocaleMessage('en', en)
})

beforeEach(() => {
  getGameMock.mockResolvedValue(buildGameState())
})

afterEach(() => {
  mounted?.unmount()
  mounted = null
  getGameMock.mockReset()
  playMock.mockReset()
  drawMock.mockReset()
  putStagingMock.mockReset()
})

describe('what a seated player sees', () => {
  it('shows the table, their own tiles, whose turn it is and the rules in force', async () => {
    const w = await mountBoard()

    expect(w.get('[data-testid="game-turn"]').text()).toBe('Your turn')
    expect(w.findAll('[data-testid="game-set"]')).toHaveLength(1)
    expect(w.get('[data-testid="game-rack"]').findAll('button.game-tile')).toHaveLength(4)
    expect(w.get('[data-testid="game-pile"]').text()).toBe('Pile: 5')
    // Always in view, never behind a disclosure.
    const rules = w.get('[data-testid="game-rules"]')
    expect(rules.element.closest('details')).toBeNull()
    expect(rules.text()).toContain('make characters')
    expect(rules.text()).toContain('A set needs at least 2 tiles')
    // A game-wide limit is a running count, not only a cap.
    expect(rules.text()).toContain('at most 2 sets taken apart in the game (0 so far)')
    expect(rules.text()).toContain('a broken rule is sent back and costs a drawn tile')
    expect(rules.text()).toContain('90 seconds a turn')
  })

  it('names everyone and shows every other hand, open to the room ([R30.52])', async () => {
    const w = await mountBoard()

    const names = w.findAll('.game-board__seat-name').map((s) => s.text())
    expect(names).toEqual(['Amy: 6 left', 'Bob (you): 4 left', 'Cat: 7 left'])
    const hands = w.findAll('[data-testid="game-seat"]').map((seat) =>
      seat.findAll('.game-board__mini-tile').map((t) => t.text()).join(''),
    )
    // The viewer's own tiles are the rack below, not repeated in their chip.
    expect(hands).toEqual(['口女子氵艹田', '', '火金水土禾言糸'])
  })

  it('shows a watcher every hand, theirs being none', async () => {
    getGameMock.mockResolvedValue(buildGameState({ my_seat: null, my_rack: null }))
    const w = await mountBoard()
    expect(w.findAll('[data-testid="game-seat-tiles"]')).toHaveLength(3)
  })

  it('tells only the player on turn that it is their turn', async () => {
    const mine = await mountBoard()
    expect(mine.get('[data-testid="game-rules"]').text()).toContain('Your turn: put tiles')
    mine.unmount()

    getGameMock.mockResolvedValue(buildGameState({ my_seat: null, my_rack: null }))
    const watcher = await mountBoard()
    const watcherRules = watcher.get('[data-testid="game-rules"]').text()
    expect(watcherRules).not.toContain('Your turn')
    expect(watcherRules).toContain('On a turn: the player puts tiles on the table to make characters')
    watcher.unmount()

    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const waiting = await mountBoard()
    expect(waiting.get('[data-testid="game-rules"]').text()).not.toContain('Your turn')
  })

  it('marks an agent seat in the seat list and on the turn line ([R30.58])', async () => {
    const base = buildGameState({ seat: 2 })
    getGameMock.mockResolvedValue({
      ...base,
      seats: base.seats.map((s) => (s.seat === 2 ? { ...s, subject_id: 'a_sa', is_guest: false, is_agent: true } : s)),
    })
    const w = await mountBoard({ participantNames: { ...NAMES, a_sa: 'Study Buddy' } })

    expect(w.findAll('.game-board__seat-name').map((s) => s.text())).toEqual([
      'Amy: 6 left',
      'Bob (you): 4 left',
      'Study Buddy (agent): 7 left',
    ])
    expect(w.get('[data-testid="game-turn"]').text()).toContain('Study Buddy (agent)')
  })

  it('falls back to a numbered player for someone it has no name for', async () => {
    const w = await mountBoard({ participantNames: {} })

    expect(w.findAll('.game-board__seat-name').map((s) => s.text())).toContain('Player 1: 6 left')
  })

  it('counts down the round beside the turn clock when the round has a deadline', async () => {
    const w = await mountBoard()
    expect(w.find('[data-testid="game-round-clock"]').exists()).toBe(false)

    useActivitiesStore().setActivation(ROOM, {
      id: 'act_1',
      activityTypeId: 't1',
      startedByUserId: null,
      deadlineAt: new Date(Date.now() + 12 * 60_000 - 1000).toISOString(),
    })
    await flushPromises()
    expect(w.get('[data-testid="game-round-clock"]').text()).toContain('12')

    // Another round's deadline is not this board's.
    useActivitiesStore().setActivation(ROOM, {
      id: 'act_other',
      activityTypeId: 't1',
      startedByUserId: null,
      deadlineAt: new Date(Date.now() + 5 * 60_000).toISOString(),
    })
    await flushPromises()
    expect(w.find('[data-testid="game-round-clock"]').exists()).toBe(false)
  })

  it('pins the leading agent\'s latest word while the game runs', async () => {
    const w = await mountBoard({ teacherTip: { name: 'TA', text: 'Try taking 林 apart.' } })
    const tip = w.get('[data-testid="game-teacher-tip"]')
    expect(tip.text()).toContain('TA')
    expect(tip.text()).toContain('Try taking 林 apart.')
  })

  it('keeps the recent moves folded until asked for', async () => {
    const w = await mountBoard()
    expect((w.get('[data-testid="game-log"]').element as HTMLDetailsElement).open).toBe(false)
  })

  it('says whose turn it is when it is not theirs', async () => {
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const w = await mountBoard()

    expect(w.get('[data-testid="game-turn"]').text()).toBe('Waiting for Amy')
  })
})

describe('the turn clock', () => {
  afterEach(() => vi.useRealTimers())

  async function mountAt(secondsAhead: number): Promise<VueWrapper> {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
    vi.setSystemTime(new Date('2026-12-14T10:00:00Z'))
    getGameMock.mockResolvedValue(
      buildGameState({ turn_deadline: new Date(Date.now() + secondsAhead * 1000).toISOString() }),
    )
    return mountBoard()
  }

  it('counts down as the turn runs', async () => {
    const w = await mountAt(45)
    expect(w.get('[data-testid="game-clock"]').text()).toBe('45 s left')

    await vi.advanceTimersByTimeAsync(5000)

    expect(w.get('[data-testid="game-clock"]').text()).toBe('40 s left')
    expect(w.get('[data-testid="game-clock"]').classes()).not.toContain('game-board__clock--low')
  })

  it('warns when ten seconds are left', async () => {
    const w = await mountAt(12)
    await vi.advanceTimersByTimeAsync(2000)

    expect(w.get('[data-testid="game-clock"]').text()).toBe('10 s left')
    expect(w.get('[data-testid="game-clock"]').classes()).toContain('game-board__clock--low')
  })

  it('says time is up rather than showing a negative count', async () => {
    const w = await mountAt(3)

    await vi.advanceTimersByTimeAsync(6000)

    expect(w.get('[data-testid="game-clock"]').text()).toBe('Time is up')
  })

  it('shows no clock once the game is over', async () => {
    getGameMock.mockResolvedValue(buildGameState({ status: 'finished', end_reason: 'time_up' }))
    const w = await mountBoard()

    expect(w.find('[data-testid="game-clock"]').exists()).toBe(false)
  })
})

describe('keyboard operation', () => {
  // jsdom does not turn Enter or Space into a click, so the claim is made where it
  // can be: every control is a native button that is not removed from the tab order,
  // which is what makes the browser do it. Playwright covers the real key presses.
  it('makes every tile and control a native, tabbable button', async () => {
    const w = await mountBoard()

    const controls = w.findAll('button')
    expect(controls.length).toBeGreaterThan(8)
    for (const control of controls) {
      expect(control.element.tagName).toBe('BUTTON')
      expect(control.element.getAttribute('type')).toBe('button')
      expect(control.attributes('tabindex')).toBeUndefined()
    }
  })

  it('tells a screen reader which tiles are selected and what each one is', async () => {
    const w = await mountBoard()
    const target = rackTile(w, 'Tile 日')
    expect(target.attributes('aria-pressed')).toBe('false')

    await target.trigger('click')

    expect(rackTile(w, 'Tile 日').attributes('aria-pressed')).toBe('true')
    expect(rackTile(w, 'Tile 月').attributes('aria-pressed')).toBe('false')
  })
})

describe('out of turn', () => {
  it('disables every tile and every control', async () => {
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const w = await mountBoard()

    for (const button of w.findAll('button.game-tile')) expect(button.attributes('disabled')).toBeDefined()
    for (const id of ['game-new-set', 'game-return', 'game-reset', 'game-play', 'game-draw']) {
      expect(w.get(`[data-testid="${id}"]`).attributes('disabled'), id).toBeDefined()
    }
    expect(w.find('[data-testid="game-add-to-set"]').exists()).toBe(false)
  })
})

describe('arranging and playing', () => {
  it('builds a play from selected tiles and sends the whole table on the version it was built on', async () => {
    const w = await mountBoard()
    playMock.mockResolvedValue({
      accepted: true,
      rejection: null,
      state: buildGameState({
        version: 4,
        seat: 2,
        table: [[{ id: 10, value: '木' }, { id: 11, value: '木' }, { id: 2, value: '木' }]],
        my_rack: [{ id: 1, value: '亻' }, { id: 3, value: '日' }, { id: 4, value: '月' }],
      }),
    })

    await rackTile(w, 'Tile 木').trigger('click')
    expect(rackTile(w, 'Tile 木').attributes('aria-pressed')).toBe('true')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')
    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(playMock).toHaveBeenCalledWith(ROOM, 3, [[10, 11, 2]], [])
    expect(w.get('[data-testid="game-turn"]').text()).toBe('Waiting for Cat')
  })

  it('keeps play disabled until something from the hand is on the table, and says why', async () => {
    const w = await mountBoard()
    expect(w.get('[data-testid="game-play"]').attributes('disabled')).toBeDefined()

    await rackTile(w, 'Tile 日').trigger('click')
    await w.get('[data-testid="game-new-set"]').trigger('click')

    expect(w.get('[data-testid="game-hint"]').text()).toBe('Every set needs at least 2 tiles.')
    expect(w.get('[data-testid="game-play"]').attributes('disabled')).toBeDefined()
  })

  it('shows tiles taken from the table as loose until they are placed again', async () => {
    const w = await mountBoard()

    await w.get('[data-testid="game-take-apart"]').trigger('click')

    const loose = w.get('[data-testid="game-loose"]')
    expect(loose.findAll('button.game-tile')).toHaveLength(2)
    expect(w.find('[data-testid="game-set"]').exists()).toBe(false)
  })

  it('starts the turn over', async () => {
    const w = await mountBoard()
    await rackTile(w, 'Tile 日').trigger('click')
    await w.get('[data-testid="game-new-set"]').trigger('click')
    expect(w.findAll('[data-testid="game-set"]')).toHaveLength(2)

    await w.get('[data-testid="game-reset"]').trigger('click')

    expect(w.findAll('[data-testid="game-set"]')).toHaveLength(1)
    expect(w.get('[data-testid="game-rack"]').findAll('button.game-tile')).toHaveLength(4)
  })

  it('draws', async () => {
    const w = await mountBoard()
    drawMock.mockResolvedValue(buildGameState({ version: 4, seat: 2 }))

    await w.get('[data-testid="game-draw"]').trigger('click')
    await flushPromises()

    expect(drawMock).toHaveBeenCalledWith(ROOM, 3)
  })

  it('offers a pass instead of a draw once the pile is empty', async () => {
    getGameMock.mockResolvedValue(buildGameState({ pile_count: 0 }))
    const w = await mountBoard()

    expect(w.get('[data-testid="game-draw"]').text()).toBe('Pass')
    expect(w.text()).toContain('The pile is empty')
  })
})

describe('when the server says no', () => {
  it('shows the translated reason, marks the set to blame and keeps the arrangement', async () => {
    const w = await mountBoard()
    playMock.mockRejectedValue(problem('activities/game-invalid-set', { set_index: 0 }))
    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')

    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="game-error"]').text()).toBe(
      'That set does not form a character. Rearrange it and try again.',
    )
    expect(w.get('[data-testid="game-set"]').classes()).toContain('game-set--bad')
    expect(w.get('[data-testid="game-set"]').findAll('button.game-tile')).toHaveLength(3)
  })

  it('does not echo an unrecognised server message to the player', async () => {
    const w = await mountBoard()
    playMock.mockRejectedValue(new ApiError({
      type: 'https://smap.local/problems/activities/game-something-new',
      title: 'x',
      status: 500,
      detail: 'SELECT secret FROM somewhere',
    }))
    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')

    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="game-error"]').text()).toBe('The move could not be sent. Try again.')
    expect(w.html()).not.toContain('SELECT secret')
  })
})

describe('someone with no seat', () => {
  it('watches the table and cannot move', async () => {
    getGameMock.mockResolvedValue(buildGameState({ my_seat: null, my_rack: null }))
    const w = await mountBoard()

    expect(w.find('[data-testid="game-watching"]').exists()).toBe(true)
    expect(w.find('[data-testid="game-rack"]').exists()).toBe(false)
    expect(w.find('[data-testid="game-play"]').exists()).toBe(false)
    expect(w.findAll('button.game-tile')).toHaveLength(0)
    expect(w.findAll('.game-set__plain-tile')).toHaveLength(2)
  })
})

describe('a finished game', () => {
  it.each([
    ['all_racks_empty', 'Every tile was played. The team cleared the game.'],
    ['stalled', 'No one could play and the pile ran out, so the game stopped.'],
    ['time_up', "The round's time ran out."],
    ['ended', 'The round was ended.'],
  ] as const)('says why it ended: %s', async (reason, line) => {
    getGameMock.mockResolvedValue(buildGameState({ status: 'finished', end_reason: reason }))
    const w = await mountBoard()

    expect(w.get('[data-testid="game-finished"]').text()).toBe(line)
    expect(w.find('[data-testid="game-turn"]').exists()).toBe(false)
    expect(w.get('[data-testid="game-play"]').attributes('disabled')).toBeDefined()
  })
})

describe('loading and failure', () => {
  it('says it is loading, then shows the game', async () => {
    let release!: (value: unknown) => void
    getGameMock.mockReturnValue(new Promise((resolve) => (release = resolve)))
    mounted = await renderView(GameBoard, { props: { chatroomId: ROOM, activationId: 'act_1' } })
    await flushPromises()
    expect(mounted.text()).toContain('Loading the game')

    release(buildGameState())
    await flushPromises()

    expect(mounted.text()).not.toContain('Loading the game')
    expect(mounted.find('[data-testid="game-turn"]').exists()).toBe(true)
  })

  it('offers a retry when the game cannot be read', async () => {
    getGameMock.mockRejectedValueOnce(problem('activities/game-not-found'))
    const w = await mountBoard()
    expect(w.get('[role="alert"]').text()).toContain('The game could not be loaded.')

    getGameMock.mockResolvedValue(buildGameState())
    await w.get('[data-testid="game-retry"]').trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="game-turn"]').exists()).toBe(true)
  })
})

describe('phase 2 board parts ([R30.56])', () => {
  const word = (id: number, value: string) => ({ id, value })

  it('names what a committed set forms, and drops it once the set is rearranged', async () => {
    const w = await mountBoard()
    expect(w.get('[data-testid="game-set-forms"]').text()).toBe('Forms 林')

    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')

    expect(w.find('[data-testid="game-set-forms"]').exists()).toBe(false)
  })

  it('lists recent moves newest first, with a penalty told apart and no drawn tile', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({
        recent_moves: [
          { n: 1, turn: 1, seat: 0, kind: 'play', automatic: false, penalty: false, placed: 2, added: [{ tiles: [word(10, '木'), word(11, '木')], forms: ['林'] }], removed: [] },
          { n: 2, turn: 2, seat: 1, kind: 'draw', automatic: false, penalty: true, placed: 0, added: [], removed: [] },
          { n: 3, turn: 3, seat: 2, kind: 'draw', automatic: true, penalty: false, placed: 0, added: [], removed: [] },
        ],
      }),
    )
    const w = await mountBoard()
    const items = w.findAll('[data-testid="game-log-item"]').map((li) => li.text())
    expect(items).toEqual([
      'Turn 3 Cat ran out of time and drew a tile',
      "Turn 2 Bob (you)'s play broke a rule, so they drew a tile",
      'Turn 1 Amy placed 木+木',
    ])
  })

  it('shows the summary of a finished game and no pinned tip once it is over', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({
        status: 'finished',
        end_reason: 'stalled',
        summary: { turns: 9, plays: 3, draws: 4, passes: 1, automatic: 2, penalties: 1, refused: 1, dismantles_used: 2, tiles_left: 5 },
      }),
    )
    const w = await mountBoard({ teacherTip: { name: 'TA', text: 'Well played.' } })
    expect(w.get('[data-testid="game-summary-penalties"]').text()).toBe('1')
    expect(w.get('[data-testid="game-summary-tilesLeft"]').text()).toBe('5')
    expect(w.find('[data-testid="game-teacher-tip"]').exists()).toBe(false)
  })

  it('hands a finished game to the store, so its result outlives the round', async () => {
    const summary = { turns: 9, plays: 3, draws: 4, passes: 1, automatic: 2, penalties: 1, refused: 1, dismantles_used: 2, tiles_left: 5 }
    getGameMock.mockResolvedValue(buildGameState({ status: 'finished', end_reason: 'time_up', summary }))
    await mountBoard()
    expect(useActivitiesStore().getFinishedGame(ROOM)).toEqual({ activationId: 'act_1', endReason: 'time_up', summary })
  })

  it('hands nothing to the store while the game is still running', async () => {
    await mountBoard()
    expect(useActivitiesStore().getFinishedGame(ROOM)).toBeNull()
  })

  it('shows the arrangement of the player on turn read only, with no verdict on it', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({ seat: 0, staging: { seat: 0, sets: [[word(10, '木'), word(11, '木'), word(20, '口')]], loose: [] } }),
    )
    const w = await mountBoard()
    const staged = w.get('[data-testid="game-others-staging"]')
    expect(staged.text()).toContain('Amy is arranging (not played yet)')
    expect(staged.text()).toContain('口')
    // Nothing there moves a tile; each tile can only be copied ([R30.56]).
    expect(staged.findAll('button:not([data-testid="game-tile-copy"])')).toHaveLength(0)
    expect(staged.findAll('[data-testid="game-tile-copy"]')).toHaveLength(3)
    expect(staged.find('[data-testid="game-set-forms"]').exists()).toBe(false)
  })

  it('says so when a broken rule cost the turn', async () => {
    const w = await mountBoard()
    playMock.mockResolvedValue({
      accepted: false,
      rejection: { code: 'activities/game-invalid-set', set_index: 0 },
      state: buildGameState({ version: 4, seat: 2 }),
    })
    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')
    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="game-refused"]').text()).toBe(
      'A set in your play did not form a character. Your turn ended and you drew a tile.',
    )
    expect(w.find('[data-testid="game-error"]').exists()).toBe(false)
  })

  it.each([
    ['character', false, 'A set in your play was not a valid word.'],
    [
      'component',
      true,
      'A set in your play did not form a character, or its components were in the wrong order or arrangement.',
    ],
  ] as const)('names what a %s set must form when a refused play cost the turn', async (unit, placement, reason) => {
    const rules = { unit, min_set_size: 2, max_dismantles: 2, turn_seconds: 90, placement }
    getGameMock.mockResolvedValue(buildGameState({ rules, ...(placement ? { table_structures: ['lr'] } : {}) }))
    const w = await mountBoard()
    playMock.mockResolvedValue({
      accepted: false,
      rejection: { code: 'activities/game-invalid-set', set_index: 0 },
      state: buildGameState({ rules, version: 4, seat: 2 }),
    })
    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')
    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="game-refused"]').text()).toBe(`${reason} Your turn ended and you drew a tile.`)
  })

  it('says nothing was drawn when a refused play met an empty pile', async () => {
    const w = await mountBoard()
    const passed = { n: 4, turn: 4, seat: 1, kind: 'pass' as const, automatic: false, penalty: true, placed: 0, added: [], removed: [] }
    playMock.mockResolvedValue({
      accepted: false,
      rejection: { code: 'activities/game-set-too-small', set_index: 0 },
      state: buildGameState({ version: 4, seat: 2, pile_count: 0, recent_moves: [passed] }),
    })
    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')
    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="game-refused"]').text()).toBe(
      'A set in your play had too few tiles. Your turn ended; the pile was empty, so you drew nothing.',
    )
    expect(w.get('[data-testid="game-log-item"]').text()).toBe(
      "Turn 4 Bob (you)'s play broke a rule; the pile was empty, so the turn passed",
    )
  })

  it('keeps keyboard focus on a character while it is moved along a word', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({
        rules: { unit: 'character', min_set_size: 2, max_dismantles: null, turn_seconds: 90 },
        table: [[word(10, '腦'), word(11, '電'), word(12, '人')]],
        table_forms: [[]],
      }),
    )
    mounted = await renderView(GameBoard, {
      props: { chatroomId: ROOM, activationId: 'act_1', participantNames: NAMES },
      attachTo: document.body,
    })
    await flushPromises()
    const right = () => mounted!.get('[data-testid="game-set"] [data-tile="10"] [data-testid="game-move-right"]')
    ;(right().element as HTMLElement).focus()
    await right().trigger('click')
    await flushPromises()

    expect(document.activeElement).toBe(right().element)
    await right().trigger('click')
    await flushPromises()
    const faces = mounted.get('[data-testid="game-set"]').findAll('button.game-tile').map((b) => b.text())
    expect(faces).toEqual(['電', '人', '腦'])
    // At the end of the word there is no right arrow left; focus lands on its left one.
    expect((document.activeElement as HTMLElement).dataset.testid).toBe('game-move-left')
  })

  it('previews the sets taken apart against the per-turn limit', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({ rules: { unit: 'component', min_set_size: 2, max_dismantles: null, max_dismantles_per_turn: 1, turn_seconds: 90 } }),
    )
    const w = await mountBoard()
    expect(w.get('[data-testid="game-taken-apart"]').text()).toBe('Sets taken apart this turn: 0 of 1')
    await rackTile(w, 'Tile 木').trigger('click')
    await w.get('[data-testid="game-add-to-set"]').trigger('click')
    expect(w.get('[data-testid="game-taken-apart"]').text()).toBe('Sets taken apart this turn: 1 of 1')
  })

  it('lets a player reorder the characters of a word, and not the parts of a character', async () => {
    const w = await mountBoard()
    expect(w.find('[data-testid="game-move-right"]').exists()).toBe(false)
    w.unmount()
    mounted = null

    getGameMock.mockResolvedValue(
      buildGameState({
        rules: { unit: 'character', min_set_size: 2, max_dismantles: null, turn_seconds: 90 },
        table: [[word(10, '腦'), word(11, '電')]],
        table_forms: [[]],
      }),
    )
    const v = await mountBoard()
    await v.get('[data-testid="game-move-right"]').trigger('click')
    const faces = v.get('[data-testid="game-set"]').findAll('button.game-tile').map((b) => b.text())
    expect(faces).toEqual(['電', '腦'])
    expect(v.get('[data-testid="game-reset"]').attributes('disabled')).toBeUndefined()
  })
})

describe('closing', () => {
  it('asks to be closed', async () => {
    const w = await mountBoard()
    await w.get('[data-testid="game-close"]').trigger('click')
    expect(w.emitted('close')).toHaveLength(1)
  })

  it('leaves the title and close control to a surrounding drawer', async () => {
    const w = await mountBoard({ showHeader: false })
    expect(w.find('[data-testid="game-close"]').exists()).toBe(false)
    expect(w.find('.game-board__title').exists()).toBe(false)
  })
})

describe('placement ([R30.55])', () => {
  const placedGame = (overrides: Record<string, unknown> = {}) =>
    buildGameState({
      rules: { unit: 'component', min_set_size: 2, max_dismantles: 2, turn_seconds: 90, placement: true },
      table_structures: ['tb'],
      ...overrides,
    })

  it('draws a placed pair in its shape and states the rule', async () => {
    getGameMock.mockResolvedValue(placedGame())
    const w = await mountBoard()
    expect(w.get('[data-testid="game-set-tiles"]').attributes('data-structure')).toBe('tb')
    expect(w.get('[data-testid="game-set-tiles"]').classes()).toContain('game-set__tiles--stacked')
    expect(w.get('[data-testid="game-set"]').attributes('aria-label')).toBe('Set 1: 木 木, Top-bottom')
    expect(w.get('[data-testid="game-structure-tb"]').attributes('aria-pressed')).toBe('true')
    expect(w.get('[data-testid="game-rules"]').text()).toContain('left-right or top-bottom')
  })

  it('says nothing about structure in a game that does not judge it', async () => {
    const w = await mountBoard()
    expect(w.get('[data-testid="game-set-tiles"]').attributes('data-structure')).toBeUndefined()
    expect(w.find('[data-testid="game-structure"]').exists()).toBe(false)
    expect(w.get('[data-testid="game-rules"]').text()).not.toContain('top-bottom')
  })

  it('moves a stacked tile up and down rather than left and right', async () => {
    getGameMock.mockResolvedValue(placedGame())
    const w = await mountBoard()
    const set = w.get('[data-testid="game-set"]')
    expect(set.get('[data-testid="game-move-right"]').attributes('aria-label')).toBe('Move 木 down')
    expect(set.get('[data-testid="game-move-left"]').attributes('aria-label')).toBe('Move 木 up')
  })

  it('sends the shape the player chose for each set, and hides a form the new shape may not make', async () => {
    getGameMock.mockResolvedValue(placedGame())
    playMock.mockResolvedValue({ accepted: true, rejection: null, state: placedGame({ version: 4, seat: 2 }) })
    const w = await mountBoard()
    expect(w.find('[data-testid="game-set-forms"]').exists()).toBe(true)

    await w.get('[data-testid="game-structure-lr"]').trigger('click')
    expect(w.get('[data-testid="game-set-tiles"]').attributes('data-structure')).toBe('lr')
    expect(w.find('[data-testid="game-set-forms"]').exists()).toBe(false)

    await rackTile(w, 'Tile 日').trigger('click')
    await rackTile(w, 'Tile 月').trigger('click')
    await w.get('[data-testid="game-new-set"]').trigger('click')
    const fresh = w.findAll('[data-testid="game-set"]')[1]!
    expect(fresh.get('[data-testid="game-set-tiles"]').attributes('data-structure')).toBe('lr')
    await fresh.get('[data-testid="game-structure-tb"]').trigger('click')
    await w.get('[data-testid="game-play"]').trigger('click')
    await flushPromises()

    expect(playMock).toHaveBeenCalledWith(ROOM, 3, [[10, 11], [3, 4]], ['lr', 'tb'])
  })

  it('shows a spectator the shape without the switch', async () => {
    getGameMock.mockResolvedValue(placedGame({ my_seat: null, my_rack: null }))
    const w = await mountBoard()
    expect(w.get('[data-testid="game-set-tiles"]').attributes('data-structure')).toBe('tb')
    expect(w.find('[data-testid="game-structure"]').exists()).toBe(false)
  })
})

describe('copying a tile ([R30.56])', () => {
  function stubClipboard(writeText: unknown): void {
    Object.defineProperty(navigator, 'clipboard', {
      value: writeText === undefined ? undefined : { writeText },
      configurable: true,
      writable: true,
    })
  }
  afterEach(() => stubClipboard(undefined))

  it('copies any tile on the board out of turn, while the tiles themselves stay locked', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    getGameMock.mockResolvedValue(buildGameState({ seat: 2 }))
    const w = await mountBoard()

    for (const button of w.findAll('button.game-tile')) expect(button.attributes('disabled')).toBeDefined()
    const rackCopies = w.get('[data-testid="game-rack"]').findAll('[data-testid="game-tile-copy"]')
    expect(rackCopies).toHaveLength(4)
    expect(rackCopies[0]!.attributes('disabled')).toBeUndefined()
    expect(rackCopies[0]!.attributes('aria-label')).toBe('Copy 亻')

    await rackCopies[0]!.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('亻')
    expect(rackCopies[0]!.attributes('aria-label')).toBe('Copied 亻')

    const seatCopies = w.findAll('[data-testid="game-seat-tiles"] [data-testid="game-tile-copy"]')
    expect(seatCopies).toHaveLength(6 + 7)
    expect(w.get('[data-testid="game-set"]').findAll('[data-testid="game-tile-copy"]')).toHaveLength(2)
  })

  it('copying never selects the tile beside it', async () => {
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    const w = await mountBoard()
    await w.get('[data-testid="game-rack"]').findAll('[data-testid="game-tile-copy"]')[1]!.trigger('click')
    await flushPromises()
    expect(rackTile(w, 'Tile 木').attributes('aria-pressed')).toBe('false')
  })
})
