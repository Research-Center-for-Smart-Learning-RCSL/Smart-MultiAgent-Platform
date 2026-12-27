// A game's result outlives its round ([R30.56]). The board closes with the round, so
// the host re-reads the ended round's game once; these tests state the server's
// answer and check what the store keeps.

import { defineComponent, h, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { buildGameState, renderView } from '../../../../tests/utils'
import { useActivitiesStore } from '../stores/activities'
import { useLastGameResult } from '../composables/useLastGameResult'
import type { ActivationView, ActivityTypePublic } from '../types'

const getGameMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({ getActivityGame: getGameMock }))

const SUMMARY = { turns: 2, plays: 0, draws: 2, passes: 0, automatic: 2, penalties: 0, refused: 0, dismantles_used: 0, tiles_left: 26 }
const GAME_TYPE = {
  id: 't_game',
  name: 'Rummy',
  game: { unit: 'component', min_set_size: 2, max_dismantles: 2, turn_seconds: 180 },
} as unknown as ActivityTypePublic
const WORKSHEET_TYPE = { id: 't_sheet', name: 'Worksheet' } as unknown as ActivityTypePublic

function round(id: string, activityType: ActivityTypePublic | null = GAME_TYPE): ActivationView {
  return { id, activityTypeId: activityType?.id ?? 't_unknown', startedByUserId: null, activityType }
}

async function mountHost(roomId = ref('c1')): Promise<ReturnType<typeof useActivitiesStore>> {
  let store!: ReturnType<typeof useActivitiesStore>
  const Host = defineComponent({
    setup() {
      store = useActivitiesStore()
      useLastGameResult(roomId)
      return () => h('div')
    },
  })
  await renderView(Host)
  return store
}

async function endRound(store: ReturnType<typeof useActivitiesStore>, activation: ActivationView): Promise<void> {
  store.setActivation('c1', activation)
  await flushPromises()
  store.clearActivation('c1', activation.id)
  await flushPromises()
}

afterEach(() => {
  getGameMock.mockReset()
})

describe('when a game round ends', () => {
  it('re-reads that round’s game and keeps its result', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({ activation_id: 'act_1', status: 'finished', end_reason: 'ended', summary: SUMMARY }),
    )
    const store = await mountHost()

    await endRound(store, round('act_1'))

    expect(getGameMock).toHaveBeenCalledWith('c1')
    expect(store.getFinishedGame('c1')).toEqual({ activationId: 'act_1', endReason: 'ended', summary: SUMMARY })
  })

  it('asks when the round’s type was never loaded', async () => {
    getGameMock.mockResolvedValue(
      buildGameState({ activation_id: 'act_1', status: 'finished', end_reason: 'time_up', summary: SUMMARY }),
    )
    const store = await mountHost()

    await endRound(store, round('act_1', null))

    expect(store.getFinishedGame('c1')?.endReason).toBe('time_up')
  })

  it('keeps nothing from a game that belongs to another round or is not finished', async () => {
    getGameMock.mockResolvedValueOnce(
      buildGameState({ activation_id: 'act_old', status: 'finished', end_reason: 'ended', summary: SUMMARY }),
    )
    const store = await mountHost()
    await endRound(store, round('act_1'))
    expect(store.getFinishedGame('c1')).toBeNull()

    getGameMock.mockResolvedValueOnce(buildGameState({ activation_id: 'act_2', status: 'active' }))
    await endRound(store, round('act_2'))
    expect(store.getFinishedGame('c1')).toBeNull()
  })

  it('keeps nothing when a new round starts while the read is in flight', async () => {
    let answer!: (value: unknown) => void
    getGameMock.mockReturnValue(new Promise((resolve) => { answer = resolve }))
    const store = await mountHost()

    await endRound(store, round('act_1'))
    store.setActivation('c1', round('act_2'))
    answer(buildGameState({ activation_id: 'act_1', status: 'finished', end_reason: 'ended', summary: SUMMARY }))
    await flushPromises()

    expect(store.getFinishedGame('c1')).toBeNull()
  })

  it('shows no result when the read fails', async () => {
    getGameMock.mockRejectedValue(new Error('not found'))
    const store = await mountHost()

    await endRound(store, round('act_1'))

    expect(store.getFinishedGame('c1')).toBeNull()
  })
})

describe('when it does not apply', () => {
  it('does not read a game for a round of a type that is not one', async () => {
    const store = await mountHost()

    await endRound(store, round('act_1', WORKSHEET_TYPE))

    expect(getGameMock).not.toHaveBeenCalled()
  })

  it('does not read again for a round the board already kept', async () => {
    const store = await mountHost()
    store.setActivation('c1', round('act_1'))
    store.recordFinishedGame('c1', { activationId: 'act_1', endReason: 'stalled', summary: SUMMARY })

    store.clearActivation('c1', 'act_1')
    await flushPromises()

    expect(getGameMock).not.toHaveBeenCalled()
    expect(store.getFinishedGame('c1')?.endReason).toBe('stalled')
  })
})
