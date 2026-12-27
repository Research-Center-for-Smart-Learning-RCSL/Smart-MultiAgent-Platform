// The copy button beside each tile ([R30.56], phase 3 AC-8): the face reaches the
// clipboard and the player is told, and a refused write says how to copy by hand.

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { i18n } from '@shared/i18n'
import en from '../locales/en.json'
import sharedEn from '../../../shared/locales/en.json'
import GameTileCopy from '../components/GameTileCopy.vue'

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@shared/composables', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useToast: () => toast,
}))

function stubClipboard(writeText: unknown): void {
  Object.defineProperty(navigator, 'clipboard', {
    value: writeText === undefined ? undefined : { writeText },
    configurable: true,
    writable: true,
  })
}

beforeAll(() => {
  i18n.global.locale.value = 'en'
  i18n.global.mergeLocaleMessage('en', { ...sharedEn, ...en })
})

afterEach(() => {
  stubClipboard(undefined)
  toast.success.mockReset()
  toast.error.mockReset()
})

describe('GameTileCopy', () => {
  it('writes the face to the clipboard and says so', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    const w = mount(GameTileCopy, { props: { face: '糹' }, global: { plugins: [i18n] } })
    expect(w.attributes('aria-label')).toBe('Copy 糹')

    await w.trigger('click')
    await flushPromises()

    expect(writeText).toHaveBeenCalledWith('糹')
    expect(toast.success).toHaveBeenCalledWith('Copied 糹')
    expect(toast.error).not.toHaveBeenCalled()
    expect(w.attributes('aria-label')).toBe('Copied 糹')
  })

  it('says how to copy by hand when the clipboard refuses', async () => {
    stubClipboard(vi.fn().mockRejectedValue(new Error('denied')))
    const w = mount(GameTileCopy, { props: { face: '糹' }, global: { plugins: [i18n] } })

    await w.trigger('click')
    await flushPromises()

    expect(toast.error).toHaveBeenCalledWith('Could not copy. Select the text and copy it manually.')
    expect(toast.success).not.toHaveBeenCalled()
    expect(w.attributes('aria-label')).toBe('Copy 糹')
  })
})
