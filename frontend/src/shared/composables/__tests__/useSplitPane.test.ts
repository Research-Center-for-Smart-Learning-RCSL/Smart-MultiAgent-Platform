// A pane beside a room's feed: open or closed, a draggable width, both remembered per
// room. The canvas and the game board share it, differing only in whether "open" is
// remembered.

import { mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useSplitPane, type SplitPaneOptions } from '../useSplitPane'

type Pane = ReturnType<typeof useSplitPane>

const PREFIX = 'smap:test:'
let wrapper: VueWrapper | null = null

function host(
  options: Partial<SplitPaneOptions> = {},
  room = ref('r1'),
  container: HTMLElement | null = null,
) {
  let pane!: Pane
  wrapper = mount(
    defineComponent({
      setup() {
        pane = useSplitPane(() => room.value, ref(container), { storagePrefix: PREFIX, ...options })
        return () => h('div')
      },
    }),
  )
  return { pane, room }
}

function stored(room = 'r1'): Record<string, unknown> | null {
  const raw = localStorage.getItem(`${PREFIX}${room}`)
  return raw ? JSON.parse(raw) : null
}

function sized(width: number): HTMLElement {
  const el = document.createElement('div')
  el.getBoundingClientRect = () => ({ left: 0, width }) as DOMRect
  return el
}

function drag(pane: Pane, toX: number): void {
  pane.startDrag(new MouseEvent('mousedown'))
  document.dispatchEvent(new MouseEvent('mousemove', { clientX: toX }))
  document.dispatchEvent(new MouseEvent('mouseup'))
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  localStorage.clear()
})

describe('opening and closing', () => {
  it('starts closed and toggles', () => {
    const { pane } = host()
    expect(pane.isOpen.value).toBe(false)

    pane.toggle()
    expect(pane.isOpen.value).toBe(true)
    pane.toggle()
    expect(pane.isOpen.value).toBe(false)
  })

  it('opens without toggling, so an already-open pane stays open', () => {
    const { pane } = host()
    pane.open()
    pane.open()
    expect(pane.isOpen.value).toBe(true)
  })

  it('leaves fullscreen when it closes', () => {
    const { pane } = host()
    pane.open()
    pane.toggleFullscreen()
    expect(pane.isFullscreen.value).toBe(true)

    pane.close()

    expect(pane.isOpen.value).toBe(false)
    expect(pane.isFullscreen.value).toBe(false)
  })
})

describe('what is remembered', () => {
  it('restores open and width per room when asked to', async () => {
    localStorage.setItem(`${PREFIX}r1`, JSON.stringify({ open: true, width: 0.6 }))
    const { pane } = host()
    await nextTick()

    expect(pane.isOpen.value).toBe(true)
    expect(pane.widthPercent.value).toBe('60%')
  })

  it('writes both when it opens', () => {
    const { pane } = host()
    pane.open()
    expect(stored()).toEqual({ open: true, width: 0.45 })
  })

  it('remembers only the width when open is not to be restored, and never opens from storage', async () => {
    localStorage.setItem(`${PREFIX}r1`, JSON.stringify({ open: true, width: 0.6 }))
    const { pane } = host({ persistOpen: false })
    await nextTick()

    expect(pane.isOpen.value).toBe(false)
    expect(pane.widthPercent.value).toBe('60%')

    pane.open()
    expect(stored()).toEqual({ width: 0.6 })
  })

  it('reloads for another room and leaves the first untouched', async () => {
    localStorage.setItem(`${PREFIX}r2`, JSON.stringify({ open: true, width: 0.3 }))
    const { pane, room } = host()
    pane.open()

    room.value = 'r2'
    await nextTick()

    expect(pane.isOpen.value).toBe(true)
    expect(pane.widthPercent.value).toBe('30%')
    expect(stored('r1')).toEqual({ open: true, width: 0.45 })
  })

  it('falls back to defaults when what is stored cannot be read', async () => {
    localStorage.setItem(`${PREFIX}r1`, '{not json')
    const { pane } = host({ defaultFraction: 0.5 })
    await nextTick()

    expect(pane.isOpen.value).toBe(false)
    expect(pane.widthPercent.value).toBe('50%')
  })
})

describe('dragging the handle', () => {
  it('sets the width from where the pointer ends up, and remembers it', () => {
    const { pane } = host({}, ref('r1'), sized(1000))
    pane.open()

    drag(pane, 400)

    expect(pane.widthPercent.value).toBe('60%')
    expect(stored()).toMatchObject({ width: 0.6 })
    expect(pane.isDragging.value).toBe(false)
  })

  it('never lets the pane take more than 70 percent', () => {
    const { pane } = host({}, ref('r1'), sized(1000))
    drag(pane, 10)
    expect(pane.widthPercent.value).toBe('70%')
  })

  it('never lets the pane shrink below its minimum width', () => {
    const { pane } = host({ minWidthPx: 300 }, ref('r1'), sized(1000))
    drag(pane, 990)
    expect(pane.widthPercent.value).toBe('30%')
  })

  it('stops following the pointer once released', () => {
    const { pane } = host({}, ref('r1'), sized(1000))
    drag(pane, 400)
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 100 }))
    expect(pane.widthPercent.value).toBe('60%')
  })
})
