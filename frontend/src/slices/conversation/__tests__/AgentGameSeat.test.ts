// The per-binding game-seat switch ([R30.58]). The test i18n harness echoes keys.

import { describe, it, expect } from 'vitest'
import { renderView } from '../../../../tests/utils'
import AgentGameSeat from '../components/AgentGameSeat.vue'
import type { BoundAgent } from '../composables/useChatroomBindings'

function boundAgent(over: Partial<BoundAgent> = {}): BoundAgent {
  return { id: 'ag_1', name: 'SA', role: 'normal', classroom_role: 'peer', plays_games: false, ...over }
}

describe('AgentGameSeat', () => {
  it('shows the stored switch and emits the flipped value', async () => {
    const off = await renderView(AgentGameSeat, { props: { agent: boundAgent(), busy: false } })
    const toggle = off.find('[role="switch"]')
    expect(toggle.attributes('aria-checked')).toBe('false')
    await toggle.trigger('click')
    expect(off.emitted('save')).toEqual([[true]])

    const on = await renderView(AgentGameSeat, { props: { agent: boundAgent({ plays_games: true }), busy: false } })
    const seated = on.find('[role="switch"]')
    expect(seated.attributes('aria-checked')).toBe('true')
    await seated.trigger('click')
    expect(on.emitted('save')).toEqual([[false]])
  })

  it('cannot be flipped while a binding write is in flight', async () => {
    const wrapper = await renderView(AgentGameSeat, { props: { agent: boundAgent(), busy: true } })
    const toggle = wrapper.find('[role="switch"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    await toggle.trigger('click')
    expect(wrapper.emitted('save')).toBeUndefined()
  })
})
