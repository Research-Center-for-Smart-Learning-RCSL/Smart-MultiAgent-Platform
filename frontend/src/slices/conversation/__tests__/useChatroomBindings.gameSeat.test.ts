// onSetGameSeat ([R30.58]): the room creator seats a bound agent in game rounds.

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { defineComponent } from 'vue'
import { createI18n } from 'vue-i18n'
import { ApiError } from '@shared/errors'

const setGameSeatMock = vi.hoisted(() => vi.fn())
const listBoundMock = vi.hoisted(() => vi.fn())

vi.mock('@shared/composables', () => ({ useToast: () => ({ error: vi.fn() }) }))
vi.mock('@slices/activities', () => ({
  activityKeys: { types: (id: string) => ['types', id] },
  listActivityTypes: vi.fn(async () => []),
}))
vi.mock('../api', () => ({
  addChatroomAgent: vi.fn(),
  getWorkspace: vi.fn(async () => ({ project_id: 'p1' })),
  listChatroomAgents: listBoundMock,
  listProjectAgentNames: vi.fn(async () => [{ id: 'ag_1', name: 'TA' }]),
  listProjectAgents: vi.fn(async () => []),
  removeChatroomAgent: vi.fn(),
  setChatroomAgentActivityControl: vi.fn(),
  setChatroomAgentCanvasAccess: vi.fn(),
  setChatroomAgentCanvasWriteAccess: vi.fn(),
  setChatroomAgentClassroomRole: vi.fn(),
  setChatroomAgentDraftAccess: vi.fn(),
  setChatroomAgentGameSeat: setGameSeatMock,
  setChatroomAgentRole: vi.fn(),
  setChatroomAgentAppearance: vi.fn(),
}))

import { useChatroomBindings } from '../composables/useChatroomBindings'
import type { Chatroom } from '../types'

function mountBindings() {
  let api!: ReturnType<typeof useChatroomBindings>
  const room = { id: 'cr_1', workspace_id: 'w1', is_moderator: false } as Chatroom
  const Host = defineComponent({
    setup() {
      api = useChatroomBindings('cr_1', () => room, {
        projectId: () => 'p1',
        needsActivityTypes: () => false,
      })
      return () => null
    },
  })
  mount(Host, {
    global: {
      plugins: [
        createI18n({ legacy: false, locale: 'en', messages: {} }),
        [VueQueryPlugin, { queryClient: new QueryClient() }],
      ],
    },
  })
  return api
}

describe('useChatroomBindings.onSetGameSeat', () => {
  beforeEach(() => {
    setGameSeatMock.mockReset()
    listBoundMock.mockResolvedValue([{ agent_id: 'ag_1', role: 'normal', plays_games: false }])
  })

  it('writes the switch and reloads the bindings', async () => {
    const api = mountBindings()
    await api.loadBindings()
    expect(api.boundAgents.value[0]?.plays_games).toBe(false)

    setGameSeatMock.mockResolvedValue(undefined)
    listBoundMock.mockResolvedValue([{ agent_id: 'ag_1', role: 'normal', plays_games: true }])
    await api.onSetGameSeat('ag_1', true)
    await flushPromises()

    expect(setGameSeatMock).toHaveBeenCalledWith('cr_1', 'ag_1', true)
    expect(api.boundAgents.value[0]?.plays_games).toBe(true)
    expect(api.bindingError.value).toBeNull()
  })

  it('tells a non-creator nothing about the switch', async () => {
    listBoundMock.mockResolvedValue([{ agent_id: 'ag_1' }])
    const api = mountBindings()
    await api.loadBindings()
    expect(api.boundAgents.value[0]).not.toHaveProperty('plays_games')
  })

  it('reports a refused write', async () => {
    const api = mountBindings()
    await api.loadBindings()
    setGameSeatMock.mockRejectedValue(new ApiError({ type: 't', title: 'Bad', status: 422 }))
    await api.onSetGameSeat('ag_1', true)
    expect(api.bindingError.value).toBe('conversation.settings.gameSeatFailed')
  })
})
