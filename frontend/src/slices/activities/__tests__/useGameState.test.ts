// The board's controller ([R30.50] to [R30.55]): what it asks the server, when it asks
// again, and what it does with an arrangement the server has moved out from under.
//
// The api module is mocked, so each test states the server's answers and the
// composable's reaction is the only thing under test.

import { defineComponent, h, nextTick, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@shared/errors'
import { buildGameState, renderView } from '../../../../tests/utils'
import { useActivitiesStore } from '../stores/activities'
import { gameErrorKey, STAGED_REREAD_MS, STAGING_DEBOUNCE_MS, useGameState, type UseGameState } from '../composables/useGameState'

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
const activationRef = ref<string | null>('act_1')

async function mountComposable(): Promise<{
  game: UseGameState
  store: ReturnType<typeof useActivitiesStore>
}> {
  let game!: UseGameState
  let store!: ReturnType<typeof useActivitiesStore>
  const Harness = defineComponent({
    setup() {
      store = useActivitiesStore()
      game = useGameState({ chatroomId: () => ROOM, activationId: () => activationRef.value })
      return () => h('div')
    },
  })
  await renderView(Harness)
  await flushPromises()
  return { game, store }
}

function problem(code: string, extra: Record<string, unknown> = {}): ApiError {
  return new ApiError({
    type: `https://smap.local/problems/${code}`,
    title: 'Rule',
    status: 422,
    ...extra,
  })
}

beforeEach(() => {
  activationRef.value = 'act_1'
  getGameMock.mockResolvedValue(buildGameState())
})

afterEach(() => {
  vi.useRealTimers()
  getGameMock.mockReset()
  playMock.mockReset()
  drawMock.mockReset()
  putStagingMock.mockReset()
})

describe('reading the game', () => {
  it('reads it once for the round in force and stages the viewer’s own rack', async () => {
    const { game } = await mountComposable()

    expect(getGameMock).toHaveBeenCalledTimes(1)
    expect(getGameMock).toHaveBeenCalledWith(ROOM)
    expect(game.staging.value?.rack).toEqual([1, 2, 3, 4])
    expect(game.myTurn.value).toBe(true)
    expect(game.faces.value.get(1)).toBe('亻')
    expect(game.faces.value.get(10)).toBe('木')
  })

  it('does not read while no round is running', async () => {
    activationRef.value = null
    const { game } = await mountComposable()

    expect(getGameMock).not.toHaveBeenCalled()
    expect(game.state.value).toBeUndefined()
    expect(game.loading.value).toBe(false)
  })

  it('shows a viewer with no seat the public view and nothing to move', async () => {
    getGameMock.mockResolvedValue(buildGameState({ my_seat: null, my_rack: null }))
    const { game } = await mountComposable()

    expect(game.seated.value).toBe(false)
    expect(game.staging.value).toBeNull()
    expect(game.canArrange.value).toBe(false)
  })

  it('is not the viewer’s turn when another seat holds it, or the game is over', async () => {
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    expect((await mountComposable()).game.myTurn.value).toBe(false)

    getGameMock.mockResolvedValue(buildGameState({ status: 'finished', end_reason: 'time_up' }))
    expect((await mountComposable()).game.myTurn.value).toBe(false)
  })

  it('reports a failed read as a failure and not as an empty board', async () => {
    getGameMock.mockRejectedValue(problem('activities/game-not-found'))
    const { game } = await mountComposable()

    expect(game.loadFailed.value).toBe(true)
    expect(game.state.value).toBeUndefined()
  })
})

describe('a new round in the same room', () => {
  it('reads the new round at once and never shows the finished one in its place', async () => {
    getGameMock.mockResolvedValueOnce(
      buildGameState({ game_id: 'g_old', activation_id: 'act_1', status: 'finished', end_reason: 'time_up' }),
    )
    const { game } = await mountComposable()
    expect(game.state.value?.game_id).toBe('g_old')

    getGameMock.mockResolvedValueOnce(buildGameState({ game_id: 'g_new', activation_id: 'act_2', version: 0 }))
    activationRef.value = 'act_2'
    await flushPromises()

    expect(getGameMock).toHaveBeenCalledTimes(2)
    expect(game.state.value?.game_id).toBe('g_new')
    expect(game.myTurn.value).toBe(true)
  })
})

describe('staying current', () => {
  it('re-reads when the room announces a newer version than the one held', async () => {
    const { store } = await mountComposable()
    getGameMock.mockResolvedValue(buildGameState({ version: 4, seat: 0 }))

    store.applyGameUpdated(ROOM, { activationId: 'act_1', version: 4 })
    await flushPromises()

    expect(getGameMock).toHaveBeenCalledTimes(2)
  })

  it('does not re-read for a version it already holds, such as its own move echoed back', async () => {
    const { store } = await mountComposable()

    store.applyGameUpdated(ROOM, { activationId: 'act_1', version: 3 })
    await flushPromises()

    expect(getGameMock).toHaveBeenCalledTimes(1)
  })

  it('re-reads after a reconnect, which is the only way to learn of a missed frame', async () => {
    const { store } = await mountComposable()

    store.requestGameRefresh(ROOM)
    await flushPromises()

    expect(getGameMock).toHaveBeenCalledTimes(2)
  })

  it('replaces an arrangement built on a table that has since moved, and says so', async () => {
    const { game, store } = await mountComposable()
    game.select(1)
    game.newSet()
    expect(game.changed.value).toBe(true)
    getGameMock.mockResolvedValue(
      buildGameState({ version: 4, table: [[{ id: 10, value: '木' }], [{ id: 5, value: '口' }]] }),
    )

    store.applyGameUpdated(ROOM, { activationId: 'act_1', version: 4 })
    await flushPromises()

    expect(game.staging.value?.sets).toEqual([[10], [5]])
    expect(game.refreshedNotice.value).toBe(true)
  })

  it('does not announce a refresh when nothing had been arranged', async () => {
    const { game, store } = await mountComposable()
    getGameMock.mockResolvedValue(buildGameState({ version: 4 }))

    store.applyGameUpdated(ROOM, { activationId: 'act_1', version: 4 })
    await flushPromises()

    expect(game.refreshedNotice.value).toBe(false)
  })
})

describe('arranging', () => {
  it('moves tiles only on the viewer’s own turn', async () => {
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const { game } = await mountComposable()

    game.select(1)
    game.newSet()

    expect(game.staging.value?.selected).toEqual([])
    expect(game.staging.value?.sets).toEqual([[10, 11]])
  })

  it('names what is in the way until a play is possible', async () => {
    const { game } = await mountComposable()
    expect(game.hint.value).toBe('nothing-played')
    expect(game.canPlay.value).toBe(false)

    game.select(2)
    game.addToSet(0)

    expect(game.hint.value).toBeNull()
    expect(game.canPlay.value).toBe(true)
  })

  it('starts the turn over from the server’s table', async () => {
    const { game } = await mountComposable()
    game.select(2)
    game.addToSet(0)

    game.resetTurn()

    expect(game.changed.value).toBe(false)
    expect(game.staging.value?.rack).toEqual([1, 2, 3, 4])
  })
})

describe('sending a play', () => {
  it('sends the whole staged table on the version it was built on and adopts the answer', async () => {
    const { game } = await mountComposable()
    playMock.mockResolvedValue({
      accepted: true,
      rejection: null,
      state: buildGameState({ version: 4, seat: 2, table: [[{ id: 10, value: '木' }, { id: 11, value: '木' }, { id: 2, value: '木' }]], my_rack: [] }),
    })
    game.select(2)
    game.addToSet(0)

    await game.play()

    expect(playMock).toHaveBeenCalledWith(ROOM, 3, [[10, 11, 2]], [])
    expect(game.state.value?.version).toBe(4)
    expect(game.myTurn.value).toBe(false)
    expect(game.refreshedNotice.value).toBe(false)
    expect(getGameMock).toHaveBeenCalledTimes(1)
  })

  it('sends nothing while a rule would be broken locally', async () => {
    const { game } = await mountComposable()

    await game.play()

    expect(playMock).not.toHaveBeenCalled()
  })

  it('adopts the state after a play that broke a rule and says the turn was lost', async () => {
    const { game } = await mountComposable()
    playMock.mockResolvedValue({
      accepted: false,
      rejection: { code: 'activities/game-invalid-set', set_index: 0 },
      state: buildGameState({ version: 4, seat: 2 }),
    })
    game.select(2)
    game.addToSet(0)

    await game.play()

    expect(game.errorKey.value).toBe('invalidSet')
    expect(game.penalised.value).toBe(true)
    expect(game.state.value?.version).toBe(4)
    expect(game.myTurn.value).toBe(false)
    expect(game.refreshedNotice.value).toBe(false)
  })

  it('keeps the arrangement and names the set a refused request blamed', async () => {
    const { game } = await mountComposable()
    playMock.mockRejectedValue(problem('activities/game-invalid-set', { set_index: 0 }))
    game.select(2)
    game.addToSet(0)

    await game.play()

    expect(game.errorKey.value).toBe('invalidSet')
    expect(game.badSetIndex.value).toBe(0)
    expect(game.staging.value?.sets).toEqual([[10, 11, 2]])
    expect(game.pending.value).toBe(false)
  })

  it('re-reads after losing a race and says the game moved on', async () => {
    const { game } = await mountComposable()
    playMock.mockRejectedValue(problem('activities/game-version-conflict'))
    getGameMock.mockResolvedValue(buildGameState({ version: 4, seat: 0 }))
    game.select(2)
    game.addToSet(0)

    await game.play()
    await flushPromises()

    expect(game.errorKey.value).toBe('versionConflict')
    expect(getGameMock).toHaveBeenCalledTimes(2)
    expect(game.myTurn.value).toBe(false)
  })

  it('does not send a second move while one is in flight', async () => {
    const { game } = await mountComposable()
    let release!: (value: unknown) => void
    drawMock.mockReturnValue(new Promise((resolve) => (release = resolve)))

    const first = game.draw()
    await nextTick()
    await game.draw()
    release(buildGameState({ version: 4, seat: 2 }))
    await first

    expect(drawMock).toHaveBeenCalledTimes(1)
  })
})

describe('drawing', () => {
  it('draws on the version held and takes the answer', async () => {
    const { game } = await mountComposable()
    drawMock.mockResolvedValue(buildGameState({ version: 4, seat: 2 }))

    await game.draw()

    expect(drawMock).toHaveBeenCalledWith(ROOM, 3)
    expect(game.myTurn.value).toBe(false)
  })

  it('is refused out of turn without asking the server', async () => {
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const { game } = await mountComposable()

    await game.draw()

    expect(drawMock).not.toHaveBeenCalled()
  })
})

describe('showing the room the arrangement ([R30.56])', () => {
  it('sends the arrangement once the player pauses, and not again while it stays the same', async () => {
    vi.useFakeTimers()
    putStagingMock.mockResolvedValue(undefined)
    const { game } = await mountComposable()
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS * 2)
    expect(putStagingMock).not.toHaveBeenCalled()

    game.select(2)
    game.addToSet(0)
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS - 100)
    expect(putStagingMock).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(200)

    expect(putStagingMock).toHaveBeenCalledTimes(1)
    expect(putStagingMock).toHaveBeenCalledWith(ROOM, 3, [[10, 11, 2]], [], [])
    game.select(1)
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS * 2)
    expect(putStagingMock).toHaveBeenCalledTimes(1)
  })

  it('shows the room a switched structure, which alone changes no tile', async () => {
    vi.useFakeTimers()
    putStagingMock.mockResolvedValue(undefined)
    getGameMock.mockResolvedValue(
      buildGameState({
        rules: { unit: 'component', min_set_size: 2, max_dismantles: 2, turn_seconds: 90, placement: true },
        table_structures: ['lr'],
      }),
    )
    const { game } = await mountComposable()
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS * 2)
    expect(putStagingMock).not.toHaveBeenCalled()

    game.restructure(0, 'tb')
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS + 10)

    expect(putStagingMock).toHaveBeenCalledWith(ROOM, 3, [[10, 11]], [], ['tb'])
    expect(game.changed.value).toBe(true)
  })

  it('shows the room a turn started over, and sends nothing when it is not the viewer’s turn', async () => {
    vi.useFakeTimers()
    putStagingMock.mockResolvedValue(undefined)
    const { game } = await mountComposable()
    game.select(2)
    game.addToSet(0)
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS + 10)
    game.resetTurn()
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS + 10)
    expect(putStagingMock).toHaveBeenLastCalledWith(ROOM, 3, [[10, 11]], [], [])

    putStagingMock.mockClear()
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    await game.reload()
    game.select(2)
    game.addToSet(0)
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS * 2)
    expect(putStagingMock).not.toHaveBeenCalled()
  })

  it('re-reads when the player on turn stages, unless that player is the viewer', async () => {
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const watcher = await mountComposable()
    watcher.store.applyGameStaged(ROOM, { activationId: 'act_1', version: 3 })
    await flushPromises()
    expect(getGameMock).toHaveBeenCalledTimes(2)

    getGameMock.mockClear()
    getGameMock.mockResolvedValue(buildGameState())
    const player = await mountComposable()
    getGameMock.mockClear()
    player.store.applyGameStaged(ROOM, { activationId: 'act_1', version: 3 })
    await flushPromises()
    expect(getGameMock).not.toHaveBeenCalled()
  })

  it('reads a burst of staging at most once per window, and the last of it at the end', async () => {
    vi.useFakeTimers()
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const { store } = await mountComposable()
    getGameMock.mockClear()
    for (let i = 0; i < 5; i += 1) {
      store.applyGameStaged(ROOM, { activationId: 'act_1', version: 3 })
      await vi.advanceTimersByTimeAsync(100)
    }
    expect(getGameMock).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(STAGED_REREAD_MS)
    expect(getGameMock).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(STAGED_REREAD_MS * 3)
    expect(getGameMock).toHaveBeenCalledTimes(2)
  })

  it('keeps the viewer’s unsent arrangement through a re-read at the same version', async () => {
    const { game } = await mountComposable()
    game.select(2)
    game.addToSet(0)
    // The server now returns the viewer's own uploaded staging, so the re-read differs.
    getGameMock.mockResolvedValue(
      buildGameState({ staging: { seat: 1, sets: [[{ id: 10, value: '木' }, { id: 11, value: '木' }, { id: 2, value: '木' }]], loose: [] } }),
    )
    await game.reload()

    expect(game.staging.value?.sets).toEqual([[10, 11, 2]])
    expect(game.refreshedNotice.value).toBe(false)
  })

  it('reads steady staging at most once per window, whatever its pace', async () => {
    vi.useFakeTimers()
    getGameMock.mockResolvedValue(buildGameState({ seat: 0 }))
    const { store } = await mountComposable()
    getGameMock.mockClear()
    const reads: number[] = []
    getGameMock.mockImplementation(async () => {
      reads.push(Date.now())
      return buildGameState({ seat: 0 })
    })
    for (let i = 0; i < 10; i += 1) {
      store.applyGameStaged(ROOM, { activationId: 'act_1', version: 3 })
      await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS)
    }
    await vi.advanceTimersByTimeAsync(STAGED_REREAD_MS * 2)

    for (let i = 1; i < reads.length; i += 1) {
      expect(reads[i]! - reads[i - 1]!).toBeGreaterThanOrEqual(STAGED_REREAD_MS)
    }
    expect(reads.length).toBeGreaterThan(1)
  })

  it('shows a fresh round the same arrangement again although its version number repeats', async () => {
    vi.useFakeTimers()
    putStagingMock.mockResolvedValue(undefined)
    const { game } = await mountComposable()
    game.select(2)
    game.addToSet(0)
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS + 10)
    expect(putStagingMock).toHaveBeenCalledTimes(1)

    getGameMock.mockResolvedValue(buildGameState({ game_id: 'g_2' }))
    await game.reload()
    game.select(2)
    game.addToSet(0)
    await vi.advanceTimersByTimeAsync(STAGING_DEBOUNCE_MS + 10)
    expect(putStagingMock).toHaveBeenCalledTimes(2)
  })

  it('drops the refused-play notice once someone else has moved', async () => {
    const { game } = await mountComposable()
    playMock.mockResolvedValue({
      accepted: false,
      rejection: { code: 'activities/game-invalid-set', set_index: 0 },
      state: buildGameState({ version: 4, seat: 2 }),
    })
    game.select(2)
    game.addToSet(0)
    await game.play()
    expect(game.penalised.value).toBe(true)

    getGameMock.mockResolvedValue(buildGameState({ version: 5, seat: 0 }))
    await game.reload()
    expect(game.penalised.value).toBe(false)
    expect(game.errorKey.value).toBeNull()
  })

  it('shows another player’s staging, never the viewer’s own echo', async () => {
    const staged = { seat: 0, sets: [[{ id: 10, value: '木' }]], loose: [{ id: 11, value: '木' }] }
    getGameMock.mockResolvedValue(buildGameState({ seat: 0, staging: staged }))
    const { game } = await mountComposable()
    expect(game.othersStaging.value).toEqual(staged)

    getGameMock.mockResolvedValue(buildGameState({ staging: { ...staged, seat: 1 } }))
    await game.reload()
    expect(game.othersStaging.value).toBeNull()
  })
})

describe('the per-turn limit ([R30.51])', () => {
  it('counts the sets a staged play takes apart and blocks it past the limit', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({ rules: { unit: 'component', min_set_size: 2, max_dismantles: null, max_dismantles_per_turn: 0, turn_seconds: 90 } }),
    )
    const { game } = await mountComposable()
    expect(game.maxTakenApart.value).toBe(0)

    game.select(2)
    game.addToSet(0)

    expect(game.takenApartCount.value).toBe(1)
    expect(game.hint.value).toBe('dismantle-limit')
    expect(game.canPlay.value).toBe(false)
    game.resetTurn()
    game.select(1)
    game.select(2)
    game.newSet()
    expect(game.takenApartCount.value).toBe(0)
    expect(game.canPlay.value).toBe(true)
  })

  it('moves a character within a staged word', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({ rules: { unit: 'character', min_set_size: 2, max_dismantles: null, turn_seconds: 90 } }),
    )
    const { game } = await mountComposable()
    game.moveInSet(0, 0, 1)
    expect(game.staging.value?.sets).toEqual([[11, 10]])
    expect(game.takenApartCount.value).toBe(1)
  })
})

describe('the clock', () => {
  it('counts down to the deadline, and is silent for a finished game', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-14T10:00:00Z'))
    getGameMock.mockResolvedValue(buildGameState({ turn_deadline: '2026-12-14T10:00:30Z' }))
    const { game } = await mountComposable()
    expect(game.secondsLeft.value).toBe(30)

    await vi.advanceTimersByTimeAsync(10_000)
    expect(game.secondsLeft.value).toBe(20)
  })

  it('reads the game when the turn runs out, which is what passes it on the server', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-14T10:00:00Z'))
    getGameMock.mockResolvedValue(buildGameState({ turn_deadline: '2026-12-14T10:00:05Z' }))
    await mountComposable()
    expect(getGameMock).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(6_500)

    expect(getGameMock.mock.calls.length).toBeGreaterThan(1)
  })

  it('stops asking after a bounded number of tries when the server never moves on', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-14T10:00:00Z'))
    getGameMock.mockResolvedValue(buildGameState({ turn_deadline: '2026-12-14T10:00:01Z' }))
    await mountComposable()

    await vi.advanceTimersByTimeAsync(120_000)

    expect(getGameMock.mock.calls.length).toBeLessThanOrEqual(1 + 10)
  })

  it('is null for a finished game', async () => {
    getGameMock.mockResolvedValue(buildGameState({ status: 'finished', end_reason: 'all_racks_empty' }))
    const { game } = await mountComposable()

    expect(game.secondsLeft.value).toBeNull()
  })
})

describe('gameErrorKey', () => {
  it.each([
    ['activities/game-version-conflict', 'versionConflict'],
    ['activities/game-not-your-turn', 'notYourTurn'],
    ['activities/game-invalid-set', 'invalidSet'],
    ['activities/game-unknown-tile', 'badArrangement'],
    ['activities/game-duplicate-tile', 'badArrangement'],
    ['activities/game-dismantle-limit', 'dismantleLimit'],
    ['activities/game-not-participant', 'notParticipant'],
    ['rate-limited', 'rateLimited'],
  ])('maps %s to %s', (code, key) => {
    expect(gameErrorKey(problem(code))).toBe(key)
  })

  it('falls back to a generic message for anything it does not know, and for a non-problem error', () => {
    expect(gameErrorKey(problem('activities/something-new'))).toBe('generic')
    expect(gameErrorKey(new Error('boom'))).toBe('generic')
  })
})
