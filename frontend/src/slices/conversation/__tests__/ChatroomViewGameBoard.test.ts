// The game board beside the feed (docs/tasks/2026-12-14-chinese-rummy-activity,
// [R30.50]): offered from the Activity tab, laid out in the canvas's slot on a wide
// screen and in a drawer on a narrow one, never together with the canvas, and gone
// when the round is.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type * as ActivitiesSlice from '@slices/activities'
import type * as CanvasSlice from '@slices/canvas'
import { renderView } from '../../../../tests/utils'
import { setAccessToken } from '@shared/transport'
import { useActivitiesStore } from '@slices/activities'
import ChatroomView from '../views/ChatroomView.vue'
import { settle, unsignedToken } from './kit'

// Plain objects rather than defineComponent: the lint rule counts the latter as
// components defined in this file, and two stubs trip it.
vi.mock('@slices/activities', async (importOriginal) => {
  const { h } = await import('vue')
  return {
    ...(await importOriginal<typeof ActivitiesSlice>()),
    GameBoard: {
      name: 'GameBoardStub',
      props: {
        chatroomId: { type: String, default: '' },
        activationId: { type: String, default: null },
        participantNames: { type: Object, default: () => ({}) },
        showHeader: { type: Boolean, default: true },
      },
      render: () => h('div', { 'data-testid': 'board-stub' }),
    },
  }
})

vi.mock('@slices/canvas', async (importOriginal) => {
  const { h } = await import('vue')
  return {
    ...(await importOriginal<typeof CanvasSlice>()),
    CanvasPanel: {
      name: 'CanvasPanelStub',
      render: () => h('div', { 'data-testid': 'canvas-stub' }),
    },
  }
})

const routes = [{ path: '/chatrooms/:chatroomId', name: 'conversation.chatroom', component: ChatroomView }]
const ROOM = 'cr_1'

const GAME_TYPE = {
  id: 'type_game',
  key: 'chinese-rummy',
  name: 'Chinese Rummy',
  payload_schema: {},
  group_config: null,
  game: { unit: 'component', min_set_size: 2, max_dismantles: 2, turn_seconds: 60 },
}

function round(id: string, activityType: unknown) {
  return {
    id,
    activityTypeId: 'type_game',
    startedByUserId: null,
    activityType,
    startedByAgentId: null,
    startedByAgentName: null,
    deadlineAt: null,
    brief: null,
  } as never
}

let width = 0
beforeEach(() => {
  width = window.innerWidth
  window.innerWidth = 1440
  localStorage.clear()
  setAccessToken(
    unsignedToken({ sub: 'g_1', token_use: 'guest_access', display_name: 'Alice', chatroom_id: ROOM }),
  )
})
afterEach(() => {
  setAccessToken(null)
  window.innerWidth = width
  localStorage.clear()
})

async function mount(viewport = 1440) {
  window.innerWidth = viewport
  const wrapper = await renderView(ChatroomView, { routes, initialRoute: `/chatrooms/${ROOM}` })
  await settle()
  return wrapper
}

async function startGameRound(wrapper: Awaited<ReturnType<typeof mount>>) {
  useActivitiesStore().setActivation(ROOM, round('act_1', GAME_TYPE))
  await settle()
  return wrapper
}

describe('opening the board', () => {
  it('selects the Activity tab when the round starts and offers a way in, with nothing to fill in', async () => {
    const wrapper = await startGameRound(await mount())

    const selected = wrapper
      .findAll('[role="tab"]')
      .filter((tab) => tab.attributes('aria-selected') === 'true')
      .map((tab) => tab.text())
    expect(selected).toEqual(['activities.panel.tab'])
    expect(wrapper.find('[data-testid="game-open"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(false)
  })

  it('lays the board out beside the feed on a wide screen, keyed to the round', async () => {
    const wrapper = await startGameRound(await mount())

    await wrapper.get('[data-testid="game-open"]').trigger('click')
    await settle()

    const board = wrapper.findComponent({ name: 'GameBoardStub' })
    expect(board.exists()).toBe(true)
    expect(board.props('chatroomId')).toBe(ROOM)
    expect(board.props('activationId')).toBe('act_1')
    expect(board.props('showHeader')).toBe(true)
    expect(wrapper.get('section.chatroom').classes()).toContain('chatroom--canvas-open')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('opens the board in a drawer on a narrow screen, which supplies its own header', async () => {
    const wrapper = await startGameRound(await mount(800))

    // Below lg the Activity tab lives in the people drawer. The harness stubs
    // Teleport, so drawer content is reachable through the wrapper.
    await wrapper.get('button[aria-label="conversation.chatroom.people"]').trigger('click')
    await settle()
    await wrapper.get('[data-testid="game-open"]').trigger('click')
    await settle()

    const board = wrapper.findComponent({ name: 'GameBoardStub' })
    expect(board.exists()).toBe(true)
    expect(board.props('showHeader')).toBe(false)
    expect(wrapper.find('[role="dialog"] [data-testid="board-stub"]').exists()).toBe(true)
    // `lg` is the drawer size that spans the whole screen on a phone.
    const drawer = wrapper
      .findAllComponents({ name: 'SDrawer' })
      .find((d) => d.props('title') === 'activities.game.board')
    expect(drawer?.props('size')).toBe('lg')
    expect(wrapper.get('section.chatroom').classes()).not.toContain('chatroom--canvas-open')
    // The people drawer that held the button gives way to the board.
    expect(wrapper.find('[data-testid="game-open"]').exists()).toBe(false)
  })

  it('does not offer a board for a round that is not a game', async () => {
    const wrapper = await mount()

    useActivitiesStore().setActivation(
      ROOM,
      round('act_2', { id: 'type_ws', key: 'worksheet', name: 'Worksheet', payload_schema: {}, group_config: null }),
    )
    await settle()

    expect(wrapper.find('[data-testid="game-open"]').exists()).toBe(false)
  })
})

describe('sharing the slot with the canvas', () => {
  it('closes the board when the canvas is opened', async () => {
    const wrapper = await startGameRound(await mount())
    await wrapper.get('[data-testid="game-open"]').trigger('click')
    await settle()
    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(true)

    await wrapper.get('[data-testid="toggle-canvas"]').trigger('click')
    await settle()

    expect(wrapper.find('[data-testid="canvas-stub"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(false)
  })

  it('closes the canvas when the board is opened', async () => {
    const wrapper = await startGameRound(await mount())
    await wrapper.get('[data-testid="toggle-canvas"]').trigger('click')
    await settle()
    expect(wrapper.find('[data-testid="canvas-stub"]').exists()).toBe(true)

    await wrapper.get('[data-testid="game-open"]').trigger('click')
    await settle()

    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="canvas-stub"]').exists()).toBe(false)
  })
})

describe('the end of the round', () => {
  it('takes the board away with it', async () => {
    const wrapper = await startGameRound(await mount())
    await wrapper.get('[data-testid="game-open"]').trigger('click')
    await settle()
    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(true)

    useActivitiesStore().clearActivation(ROOM)
    await settle()

    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(false)
    expect(wrapper.get('section.chatroom').classes()).not.toContain('chatroom--canvas-open')
  })

  it('does not reopen by itself for the next round', async () => {
    const wrapper = await startGameRound(await mount())
    await wrapper.get('[data-testid="game-open"]').trigger('click')
    await settle()
    useActivitiesStore().clearActivation(ROOM)
    await settle()

    useActivitiesStore().setActivation(ROOM, round('act_3', GAME_TYPE))
    await settle()

    expect(wrapper.find('[data-testid="board-stub"]').exists()).toBe(false)
  })
})
