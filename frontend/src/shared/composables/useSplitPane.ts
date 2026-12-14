import { computed, onMounted, ref, watch, type Ref } from 'vue'

const MAX_FRACTION = 0.7

export interface SplitPaneOptions {
  /** localStorage namespace; the room id is appended. */
  storagePrefix: string
  defaultFraction?: number
  minWidthPx?: number
  /** Remember that the pane was open. A pane that holds a document wants this; one
   *  that belongs to a round that may have ended by the next visit does not, and
   *  only its width is remembered. */
  persistOpen?: boolean
}

/** A resizable pane beside a room's feed: open or closed, optionally fullscreen, with
 *  a width the user can drag and the browser remembers per room. */
export function useSplitPane(
  chatroomId: () => string,
  containerRef: Readonly<Ref<HTMLElement | null>> | undefined,
  options: SplitPaneOptions,
) {
  const defaultFraction = options.defaultFraction ?? 0.45
  const minWidthPx = options.minWidthPx ?? 300
  const persistOpen = options.persistOpen ?? true

  const isOpen = ref(false)
  const isFullscreen = ref(false)
  const widthFraction = ref(defaultFraction)
  const isDragging = ref(false)

  function storageKey(): string {
    return `${options.storagePrefix}${chatroomId()}`
  }

  function loadState(): void {
    isFullscreen.value = false
    try {
      const raw = localStorage.getItem(storageKey())
      const state = raw ? JSON.parse(raw) : null
      isOpen.value = persistOpen ? (state?.open ?? false) : false
      widthFraction.value = state?.width ?? defaultFraction
    } catch {
      isOpen.value = false
      widthFraction.value = defaultFraction
    }
  }

  function saveState(): void {
    try {
      localStorage.setItem(
        storageKey(),
        JSON.stringify(persistOpen ? { open: isOpen.value, width: widthFraction.value } : { width: widthFraction.value }),
      )
    } catch {
      // localStorage may be unavailable
    }
  }

  function open(): void {
    isOpen.value = true
    saveState()
  }

  function toggle(): void {
    isOpen.value = !isOpen.value
    if (!isOpen.value) isFullscreen.value = false
    saveState()
  }

  function toggleFullscreen(): void {
    isFullscreen.value = !isFullscreen.value
  }

  function close(): void {
    isOpen.value = false
    isFullscreen.value = false
    saveState()
  }

  function startDrag(e: MouseEvent): void {
    e.preventDefault()
    isDragging.value = true
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'col-resize'

    const onMove = (ev: MouseEvent): void => {
      const rect = containerRef?.value?.getBoundingClientRect()
      const containerLeft = rect?.left ?? 0
      const containerWidth = rect?.width ?? document.documentElement.clientWidth
      const next = 1 - (ev.clientX - containerLeft) / containerWidth
      widthFraction.value = Math.max(minWidthPx / containerWidth, Math.min(MAX_FRACTION, next))
    }

    const onUp = (): void => {
      isDragging.value = false
      document.body.style.userSelect = ''
      document.body.style.cursor = ''
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
      saveState()
    }

    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
  }

  const widthPercent = computed(() => `${widthFraction.value * 100}%`)

  onMounted(loadState)
  watch(() => chatroomId(), loadState)

  return { isOpen, isFullscreen, isDragging, widthPercent, open, toggle, toggleFullscreen, close, startDrag }
}
