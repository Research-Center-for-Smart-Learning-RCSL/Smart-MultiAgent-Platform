import type { Ref } from 'vue'
import { useSplitPane } from '@shared/composables/useSplitPane'

/** The canvas's pane beside the feed: remembered open or closed per room. */
export function useCanvasSplitPane(
  chatroomId: () => string,
  containerRef?: Readonly<Ref<HTMLElement | null>>,
) {
  const { widthPercent, ...pane } = useSplitPane(chatroomId, containerRef, {
    storagePrefix: 'smap:canvas:',
  })
  return { ...pane, canvasWidthPercent: widthPercent }
}
