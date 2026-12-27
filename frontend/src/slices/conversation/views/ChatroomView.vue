<template>
  <section
    ref="chatroomRef"
    class="chatroom"
    tabindex="-1"
    :class="{
      'chatroom--mobile': isMobile,
      'chatroom--tablet': isTablet,
      'chatroom--compact': isCompactDesktop,
      'chatroom--canvas-open': sidePaneOpen && !canvasSplit.isFullscreen.value,
      'chatroom--canvas-fullscreen': canvasSplit.isFullscreen.value,
    }"
    :style="[
      isMobile ? { '--kb-inset': `${keyboardInset}px` } : {},
      isDesktop ? { '--chatroom-rail-w': `${railWidth}px` } : {},
      sidePaneOpen ? { '--canvas-w': sidePaneWidth } : {},
    ]"
  >
    <ChatroomHeader
      class="chatroom__header"
      :room-name="roomName"
      :connection-state="connectionState"
      :is-mobile="isMobile"
      :is-desktop="isDesktop"
      :is-compact="isCompactDesktop"
      :agents-open="agentsDrawerOpen"
      :people-open="peopleDrawerOpen"
      :observers-present="roomQuery.data.value?.observers_present ?? false"
      :can-export="!viewerIsGuest"
      :can-settings="!viewerIsGuest"
      :can-navigate-back="!viewerIsGuest"
      @back="goBack"
      @search="surfaces.open('search')"
      @settings="goSettings"
      @export="openExport"
      @toggle-agents="surfaces.toggle('agents')"
      @toggle-people="surfaces.toggle('people')"
      @toggle-canvas="canvasSplit.toggle()"
    />

    <!-- One scrim for all three transient surfaces, because only one of them
         can be active. Placed in the grid rather than inset over it so its area
         follows the band: the feed column alone for search, everything below
         the header once a rail overlay covers the composer too.

         Pointer-only by design, and carries no key handler: `role="none"` with
         no tabindex is unreachable by keyboard, so one here could never fire.
         The keyboard equivalent is the window-level Escape handler. -->
    <div
      v-if="scrimSurface"
      class="chatroom__scrim"
      :class="`chatroom__scrim--${scrimSurface}`"
      role="none"
      @click="surfaces.close()"
    />

    <ChatroomAgentSidebar
      v-if="!isMobile"
      ref="agentsPanelEl"
      class="chatroom__agents"
      :class="{ 'chatroom__panel--open': agentsDrawerOpen }"
      :agents="agentList"
      :aria-label="t('conversation.chatroom.agents')"
      tabindex="-1"
    />

    <div class="chatroom__feed">
      <Transition name="search-panel">
        <ChatroomSearchPanel
          v-if="searchOpen"
          :query="searchQuery"
          :hits="searchHits"
          :rendered-snippets="renderedSnippets"
          :sender-label="senderLabel"
          :searching="searching"
          @update:query="searchQuery = $event"
          @search="doSearch"
          @close="surfaces.close('search')"
          @select="onSelectHit"
        />
      </Transition>

      <ol
        ref="listRef"
        class="messages"
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        :aria-label="t('conversation.chatroom.messageList')"
      >
        <li
          v-if="hasOlderMessages && !messagesPending"
          ref="loadEarlierRef"
        >
          <ChatroomLoadEarlier
            :loading="loadingOlder"
            @load="onLoadEarlier"
          />
        </li>

        <li
          v-if="messagesPending"
          class="chatroom__messages-skeleton"
        >
          <SSkeleton
            variant="rect"
            height="56px"
          />
          <SSkeleton
            variant="rect"
            height="56px"
          />
          <SSkeleton
            variant="rect"
            height="56px"
          />
        </li>

        <li v-if="messagesErrored">
          <SAlert variant="danger">
            {{ t('conversation.chatroom.loadMessagesFailed') }}
            <template #actions>
              <SButton
                variant="ghost"
                size="sm"
                @click="refetchMessages"
              >
                {{ t('conversation.chatroom.retry') }}
              </SButton>
            </template>
          </SAlert>
        </li>

        <TransitionGroup name="msg">
          <template
            v-for="item in feedItems"
            :key="item.key"
          >
            <ChatroomMessageBubble
              v-if="item.kind === 'message'"
              :message="item.message"
              :is-own="isOwnMessage(item.message)"
              :agent-color="item.message.sender_type === 'agent' ? agentColors[item.message.sender_id ?? ''] ?? null : null"
              :html="rendered[item.message.id] ?? ''"
              :sender-name="senderName(item.message)"
              :sender-is-guest="isGuestAuthor(item.message.sender_id, item.message.sender_type)"
              :agent-names="agentNames"
              :agent-names-settled="agentNamesSettled"
              :editing="editingId === item.message.id"
              :edit-draft="editDraft"
              :can-edit="canEdit(item.message)"
              :can-delete="canDelete(item.message)"
              :can-moderate-guest="canModerateSender(item.message)"
              :flash="highlightId === item.message.id"
              @start-edit="startEdit(item.message)"
              @save-edit="saveEdit"
              @cancel-edit="cancelEdit"
              @delete="confirmDelete(item.message)"
              @copy="copyMessage(item.message)"
              @remove-guest="moderateSender(item.message, false)"
              @ban-guest="moderateSender(item.message, true)"
              @download="downloadAttachment"
              @update:edit-draft="editDraft = $event"
            />
            <li
              v-else
              data-testid="feed-approval"
            >
              <ApprovalCard
                :approval="item.approval"
                :agent-names="agentNames"
              />
            </li>
          </template>
        </TransitionGroup>

        <ChatroomStreamingBubble
          v-for="[agentId, html] in streamingEntries"
          :key="`stream-${agentId}`"
          :html="html"
          :agent-name="agentNames[agentId] ?? agentId.slice(0, 8)"
          :agent-color="agentColors[agentId] ?? null"
          aria-live="off"
        />

        <li
          v-if="!messagesPending && !messagesErrored && !feedItems.length && !streamingEntries.length"
          class="chatroom__empty"
        >
          <SEmptyState
            :icon="ChatBubbleLeftRightIcon"
            :title="t('conversation.chatroom.emptyTitle')"
            :text="t('conversation.chatroom.emptyText')"
          />
        </li>
      </ol>

      <div
        v-if="showPill"
        class="chatroom__pill"
      >
        <ChatroomNewMessagesPill
          :count="newCount"
          @click="scrollToBottom(true)"
        />
      </div>
    </div>

    <!-- One grid cell (row 3) holding both notices, rather than a new row for the
         chip: the grid's rows are numbered explicitly below, so inserting one
         would renumber the composer and every breakpoint override of it. AC-11
         wants the chip directly above the composer, which is where this row
         already is. -->
    <!-- The link token lives in memory only (R24.43): after a reload there is no
         Rejoin target, so the banner points back to the shared link instead
         and offers sign-in to a visitor who holds an account. -->
    <SAlert
      v-if="guestEnd === 'expired'"
      variant="warning"
      class="chatroom__guest-banner"
    >
      {{ guestSessionStore.rejoinUrl ? t('conversation.guest.sessionExpired') : t('conversation.guest.sessionExpiredReopen') }}
      <template #actions>
        <SButton
          v-if="guestSessionStore.rejoinUrl"
          variant="ghost"
          size="sm"
          @click="$router.push(guestSessionStore.rejoinUrl!)"
        >
          {{ t('conversation.guest.rejoin') }}
        </SButton>
        <SButton
          v-else
          variant="ghost"
          size="sm"
          @click="$router.push({ name: 'identity.login' })"
        >
          {{ t('conversation.guest.signIn') }}
        </SButton>
      </template>
    </SAlert>

    <SAlert
      v-if="guestEnd === 'disabled'"
      variant="danger"
      class="chatroom__guest-banner"
    >
      {{ t('conversation.guest.guestDisabled') }}
    </SAlert>

    <!-- No Rejoin: a removed guest may come back through the link, a banned one
         may not, and this tab cannot tell which ([R13.07a]). -->
    <SAlert
      v-if="guestEnd === 'removed'"
      variant="danger"
      class="chatroom__guest-banner"
    >
      {{ t('conversation.guest.removed') }}
    </SAlert>

    <SAlert
      v-if="roomGone"
      variant="danger"
      class="chatroom__guest-banner"
    >
      {{ t('conversation.chatroom.roomGone') }}
    </SAlert>

    <div class="chatroom__typing">
      <ChatroomTypingIndicator :typers="typers" />
      <SDraftDisclosureChip v-if="draftsReadable" />
    </div>

    <ChatroomComposer
      v-model="draft"
      class="chatroom__composer"
      :disabled="guestEnd !== null || roomGone"
      :pending-uploads="pendingUploads"
      :agents="mentionables"
      @submit="send"
      @typing="emitTyping"
      @drop="onDrop"
      @pick-files="uploadFiles"
      @remove-upload="removeUpload"
    />

    <!-- Desktop right rail: tabbed People/Observer once the creator has an
         observer surface to show (a live binding or leftover observations);
         plain presence panel otherwise. -->
    <!-- No handle in the compact band: an overlay panel has no track to size. -->
    <SResizeHandle
      v-if="isDesktop && !isCompactDesktop"
      class="chatroom__rail-handle"
      :value="railWidth"
      :min="RAIL_MIN_WIDTH"
      :max="railMaxWidth"
      :label="t('conversation.chatroom.railResize')"
      invert
      @update:value="setRailWidth"
      @reset="resetRailWidth"
    />
    <div
      v-if="isDesktop"
      ref="peoplePanelEl"
      class="chatroom__presence"
      :class="{ 'chatroom__panel--open': peopleDrawerOpen }"
      role="complementary"
      :aria-label="t('conversation.chatroom.people')"
      tabindex="-1"
    >
      <STabs
        v-if="showRailTabs"
        v-model="railTab"
        :tabs="railTabs"
        fill
      >
        <template #tab-people>
          <ChatroomPresence
            v-bind="presenceProps"
            @update-display-name="onUpdateGuestDisplayName"
            @remove-guest="(id, name) => moderateGuest(id, name, false)"
            @ban-guest="(id, name) => moderateGuest(id, name, true)"
          />
        </template>
        <template #tab-observer>
          <ObserverPanel
            :observer-agents="observations.observerAgents.value"
            :observations="observations.observations.value"
            :loading="observations.observationsLoading.value"
            :has-more="observations.hasMore.value"
            :loading-more="observations.loadingMore.value"
            :agent-names="agentNames"
            :is-error="observations.observationsError.value"
            :roster-known="rosterKnown"
            @release="openRelease"
            @delete="onObservationDelete"
            @load-earlier="observations.loadEarlier"
            @retry="observations.refetch"
          />
        </template>
        <template #tab-activity>
          <ActivityPanel
            :chatroom-id="chatroomId"
            :project-id="observerProjectId"
            :is-creator="observations.isCreator.value"
            :drafts-readable="draftsReadable"
            @draft="(key, payload) => drafts.reportActivity(key, payload)"
            @draft-clear="(key) => drafts.clearActivity(key)"
            @open-board="openGameBoard"
          />
        </template>
      </STabs>
      <ChatroomPresence
        v-else
        v-bind="presenceProps"
        @update-display-name="onUpdateGuestDisplayName"
        @remove-guest="(id, name) => moderateGuest(id, name, false)"
        @ban-guest="(id, name) => moderateGuest(id, name, true)"
      />
    </div>

    <LazyCanvasPanel
      v-if="canvasSplit.isOpen.value"
      class="chatroom__canvas"
      :chatroom-id="chatroomId"
      :chatroom-name="roomName"
      :is-fullscreen="canvasSplit.isFullscreen.value"
      :viewer-name="canvasViewerName"
      :participant-names="userNames"
      @close="canvasSplit.close()"
      @toggle-fullscreen="canvasSplit.toggleFullscreen()"
    />

    <!-- Resize handle between feed and canvas panel. -->
    <!-- eslint-disable-next-line vuejs-accessibility/no-static-element-interactions -->
    <div
      v-if="canvasSplit.isOpen.value && !canvasSplit.isFullscreen.value"
      role="separator"
      tabindex="0"
      :aria-label="t('canvas.title')"
      class="chatroom__canvas-handle"
      @mousedown="canvasSplit.startDrag($event)"
    />

    <!-- Game board: the canvas's slot, so the two share the grid rules below. Only
         one can be open ([R30.50]); below lg it is a drawer instead. -->
    <GameBoard
      v-if="gameInPane"
      class="chatroom__canvas"
      :chatroom-id="chatroomId"
      :activation-id="activeActivationId"
      :participant-names="seatNames"
      :teacher-tip="teacherTip"
      @close="gameSplit.close()"
    />
    <!-- eslint-disable-next-line vuejs-accessibility/no-static-element-interactions -->
    <div
      v-if="gameInPane"
      role="separator"
      tabindex="0"
      :aria-label="t('activities.game.board')"
      class="chatroom__canvas-handle"
      @mousedown="gameSplit.startDrag($event)"
    />
    <SDrawer
      v-if="!isDesktop"
      :open="gameSplit.isOpen.value"
      side="right"
      size="lg"
      :title="t('activities.game.board')"
      @close="gameSplit.close()"
    >
      <GameBoard
        v-if="gameSplit.isOpen.value"
        :chatroom-id="chatroomId"
        :activation-id="activeActivationId"
        :participant-names="seatNames"
        :teacher-tip="teacherTip"
        :show-header="false"
      />
    </SDrawer>

    <!-- Agents drawer: mobile only (tablet keeps the agents rail). -->
    <SDrawer
      v-if="isMobile"
      :open="agentsDrawerOpen"
      side="left"
      :title="t('conversation.chatroom.agents')"
      @close="surfaces.close('agents')"
    >
      <ChatroomAgentSidebar :agents="agentList" />
    </SDrawer>
    <!-- Presence drawer: mobile + tablet (presence rail only exists at lg+). -->
    <SDrawer
      v-if="!isDesktop"
      :open="peopleDrawerOpen"
      side="right"
      :title="t('conversation.chatroom.people')"
      @close="surfaces.close('people')"
    >
      <STabs
        v-if="showRailTabs"
        v-model="railTab"
        :tabs="railTabs"
      >
        <template #tab-people>
          <ChatroomPresence
            v-bind="presenceProps"
            @update-display-name="onUpdateGuestDisplayName"
            @remove-guest="(id, name) => moderateGuest(id, name, false)"
            @ban-guest="(id, name) => moderateGuest(id, name, true)"
          />
        </template>
        <template #tab-observer>
          <ObserverPanel
            :observer-agents="observations.observerAgents.value"
            :observations="observations.observations.value"
            :loading="observations.observationsLoading.value"
            :has-more="observations.hasMore.value"
            :loading-more="observations.loadingMore.value"
            :agent-names="agentNames"
            :is-error="observations.observationsError.value"
            :roster-known="rosterKnown"
            @release="openRelease"
            @delete="onObservationDelete"
            @load-earlier="observations.loadEarlier"
            @retry="observations.refetch"
          />
        </template>
        <template #tab-activity>
          <ActivityPanel
            :chatroom-id="chatroomId"
            :project-id="observerProjectId"
            :is-creator="observations.isCreator.value"
            :drafts-readable="draftsReadable"
            @draft="(key, payload) => drafts.reportActivity(key, payload)"
            @draft-clear="(key) => drafts.clearActivity(key)"
            @open-board="openGameBoard"
          />
        </template>
      </STabs>
      <ChatroomPresence
        v-else
        v-bind="presenceProps"
        @update-display-name="onUpdateGuestDisplayName"
        @remove-guest="(id, name) => moderateGuest(id, name, false)"
        @ban-guest="(id, name) => moderateGuest(id, name, true)"
      />
    </SDrawer>

    <ChatroomExportModal
      :open="exportOpen"
      :phase="exportPhase"
      @close="closeExport"
      @submit="onExportSubmit"
      @download="downloadExport"
      @retry="retryExport"
      @check-again="checkExportAgain"
    />

    <ObservationReleaseDialog
      ref="releaseDialogRef"
      :open="releaseTarget !== null"
      :observation="releaseTarget"
      :disclose="roomQuery.data.value?.disclose_observers ?? true"
      :normal-agents="releasableAgents"
      @close="releaseTarget = null"
      @submit="onReleaseSubmit"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, useTemplateRef, watch, type ComponentPublicInstance, type Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { useI18n } from 'vue-i18n'

import { useToast, useBreakpoint, useVisualViewport, useConfirmDialog, useFocusTrap, useResizablePanel, useSplitPane, BP } from '@shared/composables'
import {
  SAlert,
  SButton,
  SDraftDisclosureChip,
  SDrawer,
  SEmptyState,
  SResizeHandle,
  SSkeleton,
  STabs,
} from '@shared/ui'
import { ChatBubbleLeftRightIcon, EyeIcon, PlayCircleIcon, UsersIcon } from '@heroicons/vue/24/outline'
import { ApiError, ValidationError } from '@shared/errors'
import { isProblemWithType } from '@shared/transport'
import { useSessionStore } from '@shared/stores/session'
import { useOrchestrationStore } from '@shared/stores/orchestration'
import type { ApprovalWithVotes } from '@shared/types/workflow'
import { ApprovalCard } from '@slices/workflow'
import {
  ActivityPanel,
  GameBoard,
  getActiveActivation,
  readGameRules,
  useActivitiesStore,
  useLastGameResult,
} from '@slices/activities'
import { useCanvasSplitPane } from '@slices/canvas'

const LazyCanvasPanel = defineAsyncComponent(() =>
  import('@slices/canvas').then((m) => m.CanvasPanel),
)

import {
  accessTokenClaims,
  canonicalRoomId,
  getAccessToken,
  getGuestChatroomId,
  guestSessionId,
  isGuestSession,
  refreshAccessToken,
} from '@shared/transport'
import { useGuestSessionStore } from '../stores/guestSession'
import { latestAgentWord } from '../utils/latestAgentWord'
import { readGuestHint, writeGuestHint } from '../utils/guestHint'
import { useChatroomSocket } from '../composables/useChatroomSocket'
import { useDraftReporting } from '../composables/useDraftReporting'
import { useObservations } from '../composables/useObservations'
import { isAgentBubbleColor, type AgentBubbleColor } from '../utils/agentBubbleColors'
import { useChatroomMessages } from '../composables/useChatroomMessages'
import { useChatroomMessageEditing } from '../composables/useChatroomMessageEditing'
import { useChatroomAttachments } from '../composables/useChatroomAttachments'
import { useChatroomSearch } from '../composables/useChatroomSearch'
import { useChatroomExport } from '../composables/useChatroomExport'
import { useChatroomScroll } from '../composables/useChatroomScroll'
import { useAgentStreams } from '../composables/useAgentStreams'
import { useMarkdownEnhance } from '../composables/useMarkdownEnhance'
import { useTransientSurfaces } from '../composables/useTransientSurfaces'
import { useGuestModeration } from '../composables/useGuestModeration'
import { useConversationStore } from '../stores/conversation'
import { agentErrorMessageKey } from '../constants/agentErrors'
import { getChatroom, getWorkspace, listChatroomAgentLabels, listChatroomAgents, listChatroomMembers, listProjectAgentNames, updateGuestDisplayName, type ChatroomMember, type ExportOptions, type ReleaseBody } from '../api'
import { convKeys } from '../queries'
import type { AgentStatus } from '../components/ChatroomAgentStatusItem.vue'
import type { Message, Observation, SearchHit } from '../types'

import ChatroomHeader from '../components/ChatroomHeader.vue'
import ChatroomAgentSidebar from '../components/ChatroomAgentSidebar.vue'
import ChatroomMessageBubble from '../components/ChatroomMessageBubble.vue'
import ChatroomStreamingBubble from '../components/ChatroomStreamingBubble.vue'
import ChatroomPresence from '../components/ChatroomPresence.vue'
import ChatroomComposer from '../components/ChatroomComposer.vue'
import ChatroomTypingIndicator from '../components/ChatroomTypingIndicator.vue'
import ChatroomSearchPanel from '../components/ChatroomSearchPanel.vue'
import ChatroomExportModal from '../components/ChatroomExportModal.vue'
import ChatroomNewMessagesPill from '../components/ChatroomNewMessagesPill.vue'
import ChatroomLoadEarlier from '../components/ChatroomLoadEarlier.vue'
import ObserverPanel from '../components/ObserverPanel.vue'
import ObservationReleaseDialog from '../components/ObservationReleaseDialog.vue'

const { t } = useI18n()
const toast = useToast()
const { confirm } = useConfirmDialog()
const route = useRoute()
const router = useRouter()
const store = useConversationStore()
const qc = useQueryClient()
const session = useSessionStore()
const orchStore = useOrchestrationStore()
const activitiesStore = useActivitiesStore()
const chatroomId = route.params.chatroomId as string
const projectId = (route.params.projectId as string) || ''
useLastGameResult(chatroomId)

// Who "you" are in this room: the guest session when a guest token is held,
// otherwise the signed-in user. Guest first, because `session.me` can still be
// set from an earlier sign-in while a guest token is active, and the server
// knows this viewer only by the token it is sending.
const viewerId = computed(() => viewer.value?.id ?? null)
// The stored name a rename returned, shown until the roster re-read carries it
// (then cleared, so a later rename from another tab shows through the roster).
const guestNameOverride = ref<string | null>(null)
const { width: viewportWidth, isMobile, isTablet, isDesktop } = useBreakpoint()
const { keyboardInset } = useVisualViewport(() => isMobile.value)

// The fourth band 07-conversation.md:238 needs and useBreakpoint does not
// expose. Derived locally from the exported width rather than widening the
// shared composable for one consumer; if a second view needs it, promote it
// there instead of copying this (FU-2).
const isCompactDesktop = computed(() => viewportWidth.value >= BP.lg && viewportWidth.value < BP.xl)

// Desktop right-rail width (R24.32). 200px was the historical fixed width, so it
// stays both the default and the floor: nothing regresses for a user who never
// drags.
//
// The ceiling is derived from the grid's own box, not the viewport: the app
// shell spends up to --sidebar-width (260px) before .chatroom sees any width,
// and collapsing that sidebar fires no window `resize`. Measuring the element
// is what makes "the message column always retains its minimum share" true
// rather than approximately true.
const RAIL_MIN_WIDTH = 200
// Keep in step with .chatroom's grid-template-columns below.
const AGENTS_RAIL_WIDTH = 220
const RAIL_HANDLE_WIDTH = 10
const MIN_FEED_WIDTH = 360
const chatroomRef = useTemplateRef<HTMLElement>('chatroomRef')
const {
  width: railWidth,
  maxWidth: railMaxWidth,
  setWidth: setRailWidth,
  reset: resetRailWidth,
} = useResizablePanel({
  storageKey: 'smap-chatroom-rail-w',
  defaultWidth: RAIL_MIN_WIDTH,
  min: RAIL_MIN_WIDTH,
  max: 720,
  container: chatroomRef,
  reserve: AGENTS_RAIL_WIDTH + RAIL_HANDLE_WIDTH + MIN_FEED_WIDTH,
})
store.setActive(chatroomId)

// Canvas split-pane state. Lazy-loaded: the Excalidraw chunk is fetched only
// when the user opens the canvas (AC-8).
const canvasSplit = useCanvasSplitPane(() => chatroomId, chatroomRef)

// The game board shares the canvas's place beside the feed. Only its width is
// remembered: a round may be over by the next visit, so "open" is never restored.
const gameSplit = useSplitPane(() => chatroomId, chatroomRef, {
  storagePrefix: 'smap:game:',
  persistOpen: false,
  defaultFraction: 0.5,
})
const gameInPane = computed(() => gameSplit.isOpen.value && isDesktop.value)
const sidePaneOpen = computed(() => canvasSplit.isOpen.value || gameInPane.value)
const sidePaneWidth = computed(() =>
  gameInPane.value ? gameSplit.widthPercent.value : canvasSplit.canvasWidthPercent.value,
)

const listRef = useTemplateRef<HTMLElement>('listRef')

// ---- room + bound agents --------------------------------------------------
// Both queries are readable by every room participant, guests included (the
// room read gate). They still degrade quietly rather than raising error UI: a
// failed read leaves the id as the room name and the agent list empty, and the
// header gating below does not depend on them for an anonymous guest.

const roomQuery = useQuery({
  queryKey: convKeys.chatroom(chatroomId),
  queryFn: () => getChatroom(chatroomId),
  retry: false,
})
const isModerator = computed(() => roomQuery.data.value?.is_moderator ?? false)

const {
  messages,
  viewer,
  isOwnMessage,
  hasOlderMessages,
  loadingOlder,
  loadEarlier,
  isPending: messagesPending,
  isError: messagesErrored,
  refetchMessages,
  rendered,
  draft,
  onSend,
  confirmDelete,
  downloadAttachment,
  canEdit,
  canDelete,
  dropOlderMessage,
  refreshOlderMessage,
  reconcileOlder,
} = useChatroomMessages(
  chatroomId,
  // Report the send; useChatroomScroll owns what happens to the feed's scroll
  // position, so it is the one that resets the pill and the at-bottom flag.
  () => scrollToBottom(),
  () => agentList.value,
  () => isModerator.value,
)

// This tab entered this room as an anonymous guest. Unlike `isGuestSession` it
// survives the token: an ended session, or one a boot restore could not yet
// refresh for want of a network, holds the context and no token.
const holdsGuestContext = computed(() => getGuestChatroomId() === canonicalRoomId(chatroomId))
// A guest gets no settings, export or Back. `isGuestSession` covers an
// anonymous guest even while the room read is pending or failed;
// `viewer_is_guest` covers a registered guest, who holds an ordinary user token.
const viewerIsGuest = computed(
  () =>
    isGuestSession.value ||
    holdsGuestContext.value ||
    roomQuery.data.value?.viewer_is_guest === true,
)
const roomName = computed(() => roomQuery.data.value?.name ?? `#${chatroomId.slice(0, 8)}`)
// [R32.05]. The server has already folded the room's `disclose_drafts` into this,
// so the client never has to combine two flags and cannot get the combination
// wrong. Defaults to false while the room read is in flight: a chip that flashes
// on and off would be worse than one that arrives a moment late.
const draftsReadable = computed(() => roomQuery.data.value?.drafts_readable ?? false)

const boundAgentsQuery = useQuery({
  queryKey: convKeys.chatroomAgents(chatroomId),
  queryFn: () => listChatroomAgents(chatroomId),
  retry: false,
})

// F-10: an empty `observerAgents` means "nothing bound" only once this query has
// actually answered. It retries never, so a failure leaves the same empty array
// a healthy empty room does — and the panel's alert claims an observer was
// *unbound*, which is a different and wrong statement in that state.
const rosterKnown = computed(() => boundAgentsQuery.isSuccess.value)

// Resolve workspace → project → agents to get the names of agents no longer
// bound to the room. Each query gates on the previous via `enabled`. A guest
// skips the chain: both reads are members-only and would only return 403, and
// the room agent list already names every bound agent.
const workspaceQuery = useQuery({
  queryKey: computed(() => ['conversation', 'workspace', roomQuery.data.value?.workspace_id]),
  queryFn: () => getWorkspace(roomQuery.data.value!.workspace_id),
  enabled: computed(() => !!roomQuery.data.value?.workspace_id && !viewerIsGuest.value),
  retry: false,
})

// FU-12: the name projection, not the full listing. This query runs on every
// room open and its only consumer is the id→name map below, while `AgentOut`
// carries `system_prompt` (bounded at 100k chars) — so a project with many
// agents was paying megabytes on the critical path for two fields per row.
// `useChatroomBindings` still reads the full records; it edits them.
const projectAgentsQuery = useQuery({
  queryKey: computed(() => convKeys.projectAgents(workspaceQuery.data.value?.project_id)),
  queryFn: () => listProjectAgentNames(workspaceQuery.data.value!.project_id),
  enabled: computed(() => !!workspaceQuery.data.value?.project_id),
  retry: false,
})

// Names for every agent the room's history shows, for any participant: unbound
// and deleted authors, and observers a release disclosed. The bound list cannot
// serve history (it drops unbound agents, and observers for a non-creator), and
// the project list is members-only and drops deleted agents.
// The history's agent ids at the moment a read is sent. The server answers from
// what was persisted by then, so only these ids count as asked; one that reaches
// the history while the read is in flight is asked about again. Bound late
// because the history is defined further down.
// The first read waits for the first history page, so its snapshot covers what
// the room view will label and a nameless agent is not asked about twice.
let historyAgentIdsNow: () => Set<string> = () => new Set()
const historyFirstPageSettled = ref(false)
const agentLabelsQuery = useQuery({
  queryKey: convKeys.chatroomAgentLabels(chatroomId),
  queryFn: async () => {
    const asked = [...historyAgentIdsNow()]
    return { labels: await listChatroomAgentLabels(chatroomId), asked }
  },
  enabled: historyFirstPageSettled,
  retry: false,
})

const agentColors = computed<Record<string, AgentBubbleColor>>(() =>
  Object.fromEntries((boundAgentsQuery.data.value ?? []).flatMap((a) =>
    a.role !== 'observer' && isAgentBubbleColor(a.bubble_color) ? [[a.agent_id, a.bubble_color]] : [],
  )),
)

// History labels underneath; the project's names and the room's own agent list,
// which names every bound agent, layered on top.
const agentNames = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  for (const a of agentLabelsQuery.data.value?.labels ?? []) map[a.agent_id] = a.name
  for (const a of projectAgentsQuery.data.value ?? []) map[a.id] = a.name
  for (const a of boundAgentsQuery.data.value ?? []) {
    if (a.name) map[a.agent_id] = a.name
  }
  return map
})

// "Unknown agent" is a finding, so it is stated only once the history labels have
// answered; while they load, or after a failed read, the short id keeps agents
// apart without claiming anything about them.
const agentNamesSettled = computed(() => agentLabelsQuery.isSuccess.value)
function agentLabel(id: string): string {
  return agentNames.value[id] ?? (agentNamesSettled.value ? t('conversation.chatroom.unknownAgent') : id.slice(0, 8))
}

// Human display names (message authors, everyone present, registered guests and
// anonymous guest sessions). One map resolves REST history, live WS messages,
// presence and typing; absent names fall back to a truncated id.
const membersQuery = useQuery({
  queryKey: convKeys.chatroomMembers(chatroomId),
  queryFn: () => listChatroomMembers(chatroomId),
  retry: false,
})

const userNames = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  for (const m of membersQuery.data.value ?? []) {
    if (m.display_name) map[m.user_id] = m.display_name
  }
  return map
})

// [R13.33]: the badge comes from who the participant is (roster kind, sender type),
// never from the name, so a guest cannot shed it by choosing what to be called.
const rosterGuestIds = computed(() => {
  const ids = new Set<string>()
  for (const m of membersQuery.data.value ?? []) {
    if (m.kind !== 'member') ids.add(m.user_id)
  }
  return ids
})

// A guest's message carries `sender_type: 'guest'`, so it is badged before the
// roster re-read that brings the new guest's kind lands; the viewer's own session
// is known from its token for the same reason.
function isGuestAuthor(id: string | null | undefined, senderType?: string): boolean {
  if (senderType === 'guest') return true
  if (!id) return false
  return id === guestSessionId.value || rosterGuestIds.value.has(id)
}

// The guest's own name: a rename the roster has not caught up with, then what
// the roster holds, then the name its token was issued with.
const ownRosterName = computed(() => {
  const id = viewerId.value
  return id ? (userNames.value[id] ?? null) : null
})
const guestViewerName = computed(() => {
  if (guestNameOverride.value !== null) return guestNameOverride.value
  if (ownRosterName.value) return ownRosterName.value
  const claims = accessTokenClaims.value
  return typeof claims?.display_name === 'string' ? claims.display_name : ''
})
// The name this viewer's canvas cursor broadcasts: what the room shows for them, so
// a registered guest's room label and a fresh rename are used before the account name.
const canvasViewerName = computed<string | null>(() => {
  if (isGuestSession.value) return guestViewerName.value || null
  return ownRosterName.value ?? session.me?.display_name ?? null
})
watch(ownRosterName, (name) => {
  if (name !== null && name === guestNameOverride.value) guestNameOverride.value = null
})

function agentStatus(id: string): AgentStatus {
  if (store.agentStreams[chatroomId]?.[id]) return 'streaming'
  if (store.agentThinking[chatroomId]?.has(id)) return 'thinking'
  if (store.agentErrors[chatroomId]?.[id]) return 'error'
  return 'idle'
}

// Observers are excluded from every shared surface (R28.10, locked decision
// 7): the sidebar/presence rail, mention autocomplete, and the streaming
// bubbles all derive from `agentList`, so this single filter keeps the shared
// UI identical on the creator's screen and a member's screen (matters for
// screen-sharing). Observers live only in the creator-only Observer tab.
const agentList = computed(() =>
  (boundAgentsQuery.data.value ?? [])
    .filter((a) => a.role !== 'observer')
    .map((a) => {
      const errorReason = store.agentErrors[chatroomId]?.[a.agent_id]
      return {
        id: a.agent_id,
        name: agentNames.value[a.agent_id] ?? a.agent_id.slice(0, 8),
        status: agentStatus(a.agent_id),
        ...(errorReason !== undefined && { errorReason }),
      }
    }),
)

// Autocomplete-only mention source: bound agents plus named human members.
// The send path resolves wake targets by name against `agentList` only, so a
// user whose name collides with a bound agent would summon that agent if
// suggested — exclude those collisions here so picking a person from the list
// only ever inserts plain text and never wakes an agent. Unnamed users are
// omitted since they have no handle to match.
const mentionables = computed<{ id: string; name: string }[]>(() => {
  const agentNameSet = new Set(agentList.value.map((a) => a.name.toLowerCase()))
  const users = (membersQuery.data.value ?? [])
    .filter((m): m is ChatroomMember & { display_name: string } => !!m.display_name)
    .filter((m) => !agentNameSet.has(m.display_name.toLowerCase()))
    .map((m) => ({ id: m.user_id, name: m.display_name }))
  return [...agentList.value, ...users]
})

// ---- observer agents (creator-only, R28.03) -------------------------------

const observerProjectId = computed(
  () => workspaceQuery.data.value?.project_id || projectId || undefined,
)
const observations = useObservations(chatroomId, {
  room: computed(() => roomQuery.data.value),
  boundAgents: computed(() => boundAgentsQuery.data.value),
  agentNames,
})

// Right rail switches to a tabbed People/Observer view for the creator once
// there is a surface to show — either a bound observer or observations that
// outlived one (they remain readable/releasable/deletable regardless of the
// current roster). Everyone else keeps the plain presence panel (and never
// learns an observer exists beyond the neutral disclosure chip).
const showObserverTab = computed(() => observations.hasObserverSurface.value)
// A kept game result ([R30.56]) is read in this tab, so it outlives the round.
const showActivityTab = computed(
  () =>
    observations.isCreator.value
    || !!activitiesStore.getActivation(chatroomId)
    || !!activitiesStore.getFinishedGame(chatroomId),
)
const showRailTabs = computed(() => showObserverTab.value || showActivityTab.value)
// Search, agents and people/observer are one mutually exclusive group wherever
// more than one of them is transient (Q-5/Q-8). The coordinator holds that
// single owner plus the focus-restoration target; the three booleans below are
// projections of it, kept under their old names because the drawers, the header
// and the panel classes all read them.
//
// Declared here (ahead of its drawer markup) so the W-3 visibility computed
// below can read `peopleDrawerOpen` without a temporal-dead-zone hit under the
// immediate watch.
const surfaces = useTransientSurfaces(chatroomRef)
const searchOpen = computed(() => surfaces.isOpen('search'))
const agentsDrawerOpen = computed(() => surfaces.isOpen('agents'))
const peopleDrawerOpen = computed(() => surfaces.isOpen('people'))
const railTab = ref<'people' | 'observer' | 'activity'>('people')
const railTabs = computed(() => [
  { key: 'people', label: t('conversation.chatroom.people'), icon: UsersIcon },
  ...(showObserverTab.value
    ? [{
        key: 'observer',
        label: t('conversation.observers.tab'),
        icon: EyeIcon,
        ariaLabel: t('conversation.observers.badgeAria', { n: observations.unreadCount.value }),
        badgeLive: true,
        ...(observations.unreadCount.value && { badge: observations.unreadCount.value }),
      }]
    : []),
  ...(showActivityTab.value
    ? [{ key: 'activity', label: t('activities.panel.tab'), icon: PlayCircleIcon }]
    : []),
])
// The Observer tab can now disappear from a live session — not just on a fresh
// mount — because its visibility tracks mutable observation data (§7 of
// observation-binding-cleanup): deleting the last stranded observation while
// no observer is bound flips `hasObserverSurface` false with the tab still
// selected. Left alone, `railTab` would point at a key STabs no longer renders
// a panel for (empty rail). Fall back to the first tab that still exists.
watch(railTabs, (tabs) => {
  // 'people' is always the first, unconditional entry — the one tab that can
  // never disappear out from under the current selection.
  if (!tabs.some((tab) => tab.key === railTab.value)) {
    railTab.value = 'people'
  }
})
// A round starting is the one moment the class has to act, and the form lives in
// this tab; leaving the selection on People made every participant find it by
// hand (CRAT lab retrial). Keyed on the activation id, so a later tab choice
// stands until the next round starts. Only the selection moves: the mobile and
// tablet drawer is left closed so it never covers a message being typed.
watch(
  () => activitiesStore.getActivation(chatroomId)?.id,
  (activationId) => {
    if (activationId) railTab.value = 'activity'
  },
  { immediate: true },
)
// The ended round's result is read after the round has gone, so the tab vanishes for
// that moment and the selection falls back to People; bring both back together.
watch(
  () => activitiesStore.getFinishedGame(chatroomId)?.activationId,
  (activationId) => {
    if (activationId && !activitiesStore.getActivation(chatroomId)) railTab.value = 'activity'
  },
)
// W-3 (B.3/B.8): the panel is only actually visible when the Observer tab is
// selected AND its container is on screen — the desktop rail is always shown,
// but on mobile/tablet the tab lives inside the people drawer. Tracking railTab
// alone left `panelOpen` stuck true after the drawer closed, so the unread
// badge stopped counting.
// F-12: `isCompactDesktop` is strictly inside `isDesktop`, and in that band the
// presence rail is `visibility: hidden` and translated off-screen unless
// `.chatroom__panel--open`. Treating the tab selection alone as "open" there
// pinned `unreadCount` at 0 behind a panel nobody could see.
const observerPanelVisible = computed(
  () =>
    railTab.value === 'observer' &&
    ((isDesktop.value && !isCompactDesktop.value) || peopleDrawerOpen.value),
)
watch(observerPanelVisible, (visible) => observations.setPanelOpen(visible), { immediate: true })

// Normal-role bound agents (names resolved) offered as private-release targets.
const releasableAgents = computed(() =>
  (boundAgentsQuery.data.value ?? [])
    .filter((a) => a.role !== 'observer')
    .map((a) => ({ id: a.agent_id, name: agentNames.value[a.agent_id] ?? a.agent_id.slice(0, 8) })),
)

const releaseTarget = ref<Observation | null>(null)
const releaseDialogRef = ref<InstanceType<typeof ObservationReleaseDialog> | null>(null)

function openRelease(o: Observation): void {
  releaseTarget.value = o
}

async function onReleaseSubmit(body: ReleaseBody): Promise<void> {
  const target = releaseTarget.value
  if (!target) return
  releaseDialogRef.value?.setSubmitting(true)
  try {
    await observations.release(target.id, body)
    releaseTarget.value = null
    toast.success(t('conversation.observers.releaseSuccess'))
  } catch (err) {
    // W-6 (F-10): the transport throws typed ApiError/ValidationError, never
    // an AxiosError — branch on those, not on err.response.
    // F-14: another session deleted the row. `ObservationNotFound` maps to 404,
    // which fell through to the generic failure with the dialog still open over
    // an observation the server no longer has.
    if (err instanceof ApiError && err.status === 404) {
      await observations.refetch()
      releaseTarget.value = null
      toast.info(t('conversation.observers.alreadyGone'))
      return
    }
    if (err instanceof ApiError && err.status === 409) {
      // Already released by a concurrent action — refetch and dismiss.
      await observations.refetch()
      releaseTarget.value = null
      toast.info(t('conversation.observers.alreadyReleased'))
      return
    }
    if (err instanceof ValidationError && isProblemWithType(err, '/invalid-release-target')) {
      // Targets became ineligible (e.g. an agent unbound/role-flipped since
      // the dialog opened) — surface the server's specific detail inline.
      releaseDialogRef.value?.setError(err.detail ?? t('conversation.observers.releaseFailed'))
      return
    }
    releaseDialogRef.value?.setError(t('conversation.observers.releaseFailed'))
  } finally {
    releaseDialogRef.value?.setSubmitting(false)
  }
}

async function onObservationDelete(o: Observation): Promise<void> {
  const ok = await confirm({
    title: t('conversation.observers.deleteTitle'),
    message: t('conversation.observers.deleteConfirm'),
    variant: 'warning',
  })
  if (!ok) return
  try {
    await observations.remove(o.id)
  } catch (err) {
    // F-14: the row is already gone, which is the outcome the click asked for —
    // reporting a bare failure left the reader to guess, and left the row on
    // screen until a focus refetch happened to land.
    if (err instanceof ApiError && err.status === 404) {
      await observations.refetch()
      toast.info(t('conversation.observers.alreadyGone'))
      return
    }
    toast.error(t('conversation.observers.deleteFailed'))
  }
}

// ---- composables ----------------------------------------------------------

const { moderateGuest } = useGuestModeration(chatroomId)

// A moderator acting on an anonymous guest's message ([R13.07a]).
function canModerateSender(message: Message): boolean {
  return isModerator.value && message.sender_type === 'guest' && !!message.sender_id
}

function moderateSender(message: Message, ban: boolean): void {
  if (message.sender_id) void moderateGuest(message.sender_id, senderName(message), ban)
}

// New participants appear over the room's lifetime via WebSocket: as message
// senders, in presence, and in the typing set. When one of those ids is not named
// by the roster yet, refetch it once for that id so the label resolves instead of
// staying a truncated id (the roster also names everyone present). Tracking
// attempted ids across all three sources bounds this to one refetch per id (an
// account with no display name stays unnamed without re-querying on every frame).
//
// This is an *absence* test, so it catches an id the map has never had and
// nothing else. A rename of someone already in the map is invisible to it — the
// id is present, only the value is stale — and is left to `chatroom.members_changed`
// (sent to the rooms the renamed user is present in) and the focus refetch.
// (An earlier version of this comment claimed renames were covered; they are
// not, and F-1 of the query-cache sweep found the same hole in the agent-side
// equivalent, where it also broke @mention resolution.)
const resolvedParticipantAttempts = new Set<string>()
// Kept apart so a presence or typing frame does not rescan the whole message list.
const humanSenderIds = computed(() => {
  const ids = new Set<string>()
  for (const m of messages.value) {
    if ((m.sender_type === 'user' || m.sender_type === 'guest') && m.sender_id) ids.add(m.sender_id)
  }
  return ids
})
const unnamedParticipantIds = computed(() => {
  const ids = new Set<string>()
  const sources = [humanSenderIds.value, store.presence[chatroomId] ?? [], store.typingUsers[chatroomId] ?? []]
  for (const source of sources) {
    for (const id of source) {
      if (!(id in userNames.value)) ids.add(id)
    }
  }
  return ids
})
// The query does not retry, so a failed read would otherwise leave every id it
// was asked about unnamed for the session; the next participant change asks again.
watch(
  () => membersQuery.errorUpdatedAt.value,
  () => resolvedParticipantAttempts.clear(),
)
watch(unnamedParticipantIds, (ids) => {
  let needsRefetch = false
  for (const id of ids) {
    if (!resolvedParticipantAttempts.has(id)) {
      resolvedParticipantAttempts.add(id)
      needsRefetch = true
    }
  }
  if (needsRefetch) void membersQuery.refetch()
})

// The agent-side equivalent, for an agent the history names that no source names
// yet: a release disclosing an observer arrives live, or an agent is unbound
// mid-session. An id a successful read was asked about is not asked about again,
// so an agent with no stored name costs one read, not one per frame.
// Mirrors the server's rule (`MessageRepository.agent_label_ids`): authors, and
// the observer of a released observation only.
const historyAgentIds = computed(() => {
  const ids = new Set<string>()
  for (const m of messages.value) {
    if (m.sender_type === 'agent' && m.sender_id) ids.add(m.sender_id)
    if (m.sender_type === 'system' && m.metadata?.type === 'released_observation') {
      const observer = m.metadata.observer_agent_id
      if (typeof observer === 'string' && observer) ids.add(observer)
    }
  }
  return ids
})
historyAgentIdsNow = () => historyAgentIds.value
watch(
  messagesPending,
  (pending) => {
    if (!pending) historyFirstPageSettled.value = true
  },
  { immediate: true },
)
const unnamedAgentIds = computed(() => [...historyAgentIds.value].filter((id) => !(id in agentNames.value)))
// One decision, so a new id and a landing read in the same flush cost one read.
// Re-evaluated when a read lands, which covers an id that appeared mid-flight.
const agentLabelsStale = computed(() => {
  const data = agentLabelsQuery.data.value
  if (!data || agentLabelsQuery.isFetching.value) return false
  const asked = new Set(data.asked)
  return unnamedAgentIds.value.some((id) => !asked.has(id))
})
watch(agentLabelsStale, (stale) => {
  if (stale) void agentLabelsQuery.refetch()
})

const { editingId, editDraft, startEdit, cancelEdit, saveEdit } =
  useChatroomMessageEditing(chatroomId)

const {
  pendingUploads,
  uploadFiles,
  onDrop,
  removeUpload,
  attachmentIds,
  clear: clearAttachments,
} = useChatroomAttachments(chatroomId)

const { streamingEntries } = useAgentStreams(chatroomId)

const { searchQuery, searchHits, renderedSnippets, runSearch } = useChatroomSearch(chatroomId)
const {
  phase: exportPhase,
  runExport,
  download: downloadExport,
  retry: retryExport,
  checkAgain: checkExportAgain,
  reset: resetExport,
} = useChatroomExport(chatroomId)
const liveApprovals = computed(() => orchStore.getApprovalsForRoom(chatroomId))

// One ordered feed. 07-conversation.md:988 places an approval card "at the
// chronological position where the approval was requested, interleaved with
// regular messages"; rendered as a second list after the messages, its position
// was the store's insertion order instead (F-47).
//
// Approvals are merged INTO the message order rather than the two being sorted
// together: message order comes from the server and must survive intact, and an
// optimistic send carries a client clock that a joint sort could rank ahead of
// an older persisted row. Only the approvals' placement is computed here.
//
// The ordering is deliberately not pushed into `getApprovalsForRoom`
// (shared/stores/orchestration.ts): that store has non-chatroom consumers, and
// a chatroom-specific order imposed on `shared` is a layer violation in the one
// direction that is never allowed.
type FeedItem =
  | { kind: 'message'; key: string; message: (typeof messages.value)[number] }
  | { kind: 'approval'; key: string; approval: ApprovalWithVotes }

const feedItems = computed<FeedItem[]>(() => {
  // Approvals carry `started_at`, messages `created_at`, so the merge reads a
  // per-kind key. Parsed rather than string-compared: the two sources differ in
  // sub-second precision, and `...:00Z` sorts before `...:00.000Z` lexically
  // despite naming the same instant.
  // An unparseable `started_at` is mapped to +Infinity, NOT left as NaN. NaN
  // fails EVERY `<=` test including the final drain, so a single bad timestamp
  // would strand its own card and every approval sorted after it -- silently
  // dropping a gate the user has to vote on. `orchestration.ts:65` already
  // guards the same field with `Number.isFinite`, so the case is reachable.
  // Infinity sorts such a card to the tail, where it is at least visible.
  const pending = liveApprovals.value
    .map((a) => {
      const at = Date.parse(a.started_at)
      return { approval: a, at: Number.isFinite(at) ? at : Number.POSITIVE_INFINITY }
    })
    .sort((x, y) => x.at - y.at)
  const out: FeedItem[] = []
  let next = 0
  const drainThrough = (limit: number): void => {
    while (next < pending.length && pending[next]!.at <= limit) {
      const { approval } = pending[next]!
      out.push({ kind: 'approval', key: `approval-${approval.id}`, approval })
      next++
    }
  }
  for (const m of messages.value) {
    drainThrough(Date.parse(m.created_at))
    out.push({ kind: 'message', key: m.id, message: m })
  }
  drainThrough(Number.POSITIVE_INFINITY)
  return out
})

// What the unseen counter watches. Ids, not a length: only identity can tell an
// arrival from a prepend (F-12). Approvals are in it, so one arriving while the
// reader is scrolled up raises the pill like any other item.
const feedIds = computed(() => feedItems.value.map((i) => i.key))

const {
  showPill,
  newCount,
  highlightId,
  scrollToBottom,
  scrollToMessage,
  maybeStick,
  captureBeforePrepend,
  restoreAfterPrepend,
  observeTop,
} = useChatroomScroll(listRef, feedIds)

// Debounced KaTeX/Mermaid post-processing; re-pin scroll after each update.
useMarkdownEnhance(listRef, { onAfterUpdate: maybeStick })

/** Send the draft + resolved attachments, clearing uploads on success. */
async function send(): Promise<void> {
  // Bound as an event handler, so nothing awaits this promise: a branch of
  // onSend that rejects instead of reporting its outcome would surface only as
  // an unhandled rejection (F-9). Every branch reports today — the catch is the
  // structural guarantee that the next one added has to as well.
  let ok = false
  try {
    ok = await onSend(attachmentIds())
  } catch {
    toast.error(t('conversation.chatroom.sendFailed'))
  }
  if (ok) {
    clearAttachments()
    // AC-4. Only on success: a failed send leaves the text in the composer, and
    // it is still unsent, so retracting it would hide a live draft. `onSend`
    // itself clears `draft`, so the client-side state and the server-side entry
    // are retired together.
    drafts.clearComposer()
  }
}

// ---- WebSocket + real-time state ------------------------------------------

let typingTimer: ReturnType<typeof setTimeout> | null = null
const TYPING_DEBOUNCE_MS = 3000

// NB: message sending is REST (sendMessage), independent of this socket, so the
// composer is intentionally NOT gated on `connected` — a flapping/degraded WS
// must not lock the user out of sending. The pill shows `connectionState`.
const { connectionState, channel: wsChannel } = useChatroomSocket(chatroomId, reconcileOlder)
const guestSessionStore = useGuestSessionStore()

const CLOSE_AUTH_FAILED = 4401
const CLOSE_GUEST_DISABLED = 4403
const CLOSE_ROOM_GONE = 4404
const CLOSE_GUEST_REMOVED = 4408

// A member has no guest session to record the end on, so the view holds it.
const roomGoneForMember = ref(false)

// Keyed on the context, not the token: the token may already be null. 4401 is
// the server's "re-handshake" signal (ws_auth.py), not proof the session is
// gone, so it triggers a refresh whose answer decides: only an answered
// 401/403/404 records an end, and anything else lets the reconnect proceed.
// 4404 means the room's workspace or project was deleted, for every viewer.
const unsubscribeCloseCode = wsChannel.onCloseCode((code) => {
  if (code === CLOSE_ROOM_GONE) {
    if (holdsGuestContext.value) guestSessionStore.markGone()
    else roomGoneForMember.value = true
    return
  }
  if (!holdsGuestContext.value) return
  if (code === CLOSE_AUTH_FAILED) void refreshAccessToken()
  else if (code === CLOSE_GUEST_DISABLED) guestSessionStore.markDisabled()
  else if (code === CLOSE_GUEST_REMOVED) guestSessionStore.markRemoved()
})

// The room learns of a removal before the socket's next access re-check; every
// client receives the frame, and only the named session acts on it ([R13.07a]).
wsChannel.subscribe('chatroom.guest_removed', (ev) => {
  if (holdsGuestContext.value && guestSessionId.value && ev.guest_session_id === guestSessionId.value) {
    guestSessionStore.markRemoved()
  }
})

/** How this tab's guest session in this room ended, or null while it lives. */
const guestEnd = computed(() =>
  holdsGuestContext.value && guestSessionStore.sessionState !== 'active'
    ? guestSessionStore.sessionState
    : null,
)

const roomGone = computed(() => roomGoneForMember.value || guestEnd.value === 'gone')

// An ended session, or a room that no longer exists, gets no reconnect loop:
// nothing it could reconnect to is left. Registered after useChatroomSocket's
// own mount/activate hooks, which connect, so this runs after them.
function stopSocketIfEnded(): void {
  if (guestEnd.value !== null || roomGone.value) wsChannel.disconnect()
}
watch(roomGone, stopSocketIfEnded)
watch(guestEnd, stopSocketIfEnded)
onMounted(stopSocketIfEnded)
onActivated(stopSocketIfEnded)

// A boot restore that found no network left a context and no token. The
// socket's ticket request retries the restore on its backoff; the browser
// coming back online is the moment worth not waiting for.
// Listened to only while the view is active: a KeepAlive-cached room whose
// channel onDeactivated paused must not be reopened behind another route.
function onBrowserOnline(): void {
  if (holdsGuestContext.value && guestEnd.value === null && !getAccessToken()) wsChannel.connect()
}
function listenForOnline(): void {
  window.addEventListener('online', onBrowserOnline)
}
function stopListeningForOnline(): void {
  window.removeEventListener('online', onBrowserOnline)
}
onMounted(listenForOnline)
onActivated(listenForOnline)
onDeactivated(stopListeningForOnline)

// The room's reads ran without a token while it was missing; read again once
// the session is back.
watch(guestSessionId, (now, before) => {
  if (!now || before || !holdsGuestContext.value) return
  void qc.invalidateQueries({ queryKey: convKeys.chatroom(chatroomId) })
  void qc.invalidateQueries({ queryKey: convKeys.chatroomAgents(chatroomId) })
  void qc.invalidateQueries({ queryKey: convKeys.chatroomMembers(chatroomId) })
  void qc.invalidateQueries({ queryKey: convKeys.messages(chatroomId) })
})

wsChannel.subscribe('message.updated', (ev) => void refreshOlderMessage(ev.message_id as string))
wsChannel.subscribe('message.deleted', (ev) => dropOlderMessage(ev.message_id as string))

// §32. The view owns the socket on the composer's and the activity panel's
// behalf — the activities slice must never reach it (gate #1's SLICE_DEPS), and
// `ChatroomComposer` already delegates its typing signal here.
const drafts = useDraftReporting((frame) => wsChannel.send(frame))

function emitTyping(): void {
  if (typingTimer === null) {
    wsChannel.send({ type: 'typing.start' })
  } else {
    clearTimeout(typingTimer)
  }
  typingTimer = setTimeout(() => {
    wsChannel.send({ type: 'typing.stop' })
    typingTimer = null
  }, TYPING_DEBOUNCE_MS)
  // Rides the existing burst timer rather than adding a second one (AC-3): the
  // composer already calls this once per burst, so a draft costs the room the
  // same frame rate the typing indicator always has.
  drafts.reportComposer(draft.value)
}

function onKeyDown(e: KeyboardEvent): void {
  if (!(e.ctrlKey || e.metaKey) || e.key !== 'k') return
  // A stacked modal owns the keyboard; toggling a surface underneath it is not
  // something the user can see happen. Same test as onWindowKeydown below.
  if (document.querySelector('[aria-modal="true"]')) return
  // Opening search now moves focus into its field, so the text-entry guard
  // below would otherwise swallow the very keystroke that closes it again and
  // leave the shortcut one-way.
  if (!searchOpen.value) {
    const tag = (document.activeElement as HTMLElement | null)?.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
  }
  e.preventDefault()
  surfaces.toggle('search')
}

let isUnmounted = false

async function hydrateActivityActivation(): Promise<void> {
  try {
    const activation = await getActiveActivation(chatroomId)
    if (isUnmounted) return
    if (activitiesStore.getActivation(chatroomId) !== undefined) return
    if (activation) activitiesStore.setActivation(chatroomId, activation)
    else activitiesStore.clearActivation(chatroomId)
  } catch {
    if (!isUnmounted) toast.error(t('activities.panel.loadFailed'))
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeyDown)
  void hydrateActivityActivation()
})

onBeforeUnmount(() => {
  isUnmounted = true
  document.removeEventListener('keydown', onKeyDown)
  stopListeningForOnline()
  unsubscribeCloseCode()
  if (typingTimer !== null) {
    clearTimeout(typingTimer)
    typingTimer = null
  }
})

const typers = computed(() => {
  const set = store.typingUsers[chatroomId]
  if (!set) return []
  return Array.from(set)
    .filter((uid) => uid !== viewerId.value)
    .map((uid) => ({ name: userNames.value[uid] ?? uid.slice(0, 8), isGuest: isGuestAuthor(uid) }))
})

// Only anonymous sessions are removable here; a registered guest (`room_guest`)
// is out of scope ([R13.07a], spec Q-6).
const rosterSessionIds = computed(() => {
  const ids = new Set<string>()
  for (const m of membersQuery.data.value ?? []) {
    if (m.kind === 'guest_session') ids.add(m.user_id)
  }
  return ids
})

const onlineUsers = computed(() => {
  const set = store.presence[chatroomId]
  if (!set) return []
  return Array.from(set).map((id) => ({
    id,
    isYou: id === viewerId.value,
    displayName: userNames.value[id] ?? null,
    isGuest: isGuestAuthor(id),
    removable: isModerator.value && id !== viewerId.value && rosterSessionIds.value.has(id),
  }))
})

// One binding for every participant-list render site (two layouts, tabbed or
// not), so the rename control cannot again reach only some of them.
// `viewerIsGuest` there means "may rename itself", which only an anonymous
// guest session can: a registered guest's room label was chosen at enrolment
// and has no rename endpoint.
const presenceProps = computed(() => ({
  onlineUsers: onlineUsers.value,
  agents: agentList.value,
  viewerIsGuest: isGuestSession.value,
  viewerName: guestViewerName.value,
}))

// Agent failure surfaced by the socket layer: backend agent.finished{error}
// or the client-side thinking watchdog ('timeout'). Known skip reasons get a
// specific message; anything else falls back to the generic failure. Toast
// once, then clear.
watch(
  () => store.agentError[chatroomId],
  (err) => {
    if (!err) return
    toast.error(t(agentErrorMessageKey(err)))
    store.setAgentError(chatroomId, null)
  },
)

// ---- header actions -------------------------------------------------------

const searching = ref(false)
const exportOpen = ref(false)

// Panel visibility does not survive a change of layout band: a panel left open
// in one band would otherwise reappear as an already-open drawer in whichever
// band the viewport lands in next. `reset` rather than `close` because the
// control that opened it may have been unmounted by the same resize, and
// focusing a detached node drops focus to <body>.
watch([isMobile, isCompactDesktop], () => surfaces.reset())

// Close canvas when leaving desktop: non-desktop has no toggle to dismiss it,
// and stale localStorage state would leave it invisibly "open".
watch(isDesktop, (desktop) => {
  if (!desktop && canvasSplit.isOpen.value) canvasSplit.close()
})

// At compact breakpoints the canvas hides the right rail, so close the people
// surface when the canvas opens to avoid an invisible-but-active panel.
watch(sidePaneOpen, (open) => {
  if (open && isCompactDesktop.value && peopleDrawerOpen.value) {
    surfaces.close('people')
  }
})

// ---- game board ([R30.50]) ----------------------------------------------------
// The board is keyed by the activation, not by what is known of its type: a room that
// joined late may not have the type yet, and the panel fetches it on its own.
const activeActivationId = computed(() => activitiesStore.getActivation(chatroomId)?.id ?? null)

// Seats name participants by id; a seat may be a person or an agent.
const seatNames = computed<Record<string, string>>(() => ({ ...agentNames.value, ...userNames.value }))

// The board pins the latest word of the agent that started the round, so players
// hear the teacher without leaving the board. The starting agent is on the
// activation every reader already has; no classroom role is disclosed.
const teacherTip = computed(() => {
  const activation = activitiesStore.getActivation(chatroomId)
  const agentId = activation?.startedByAgentId
  const text = latestAgentWord(messages.value, agentId)
  if (!agentId || text === null) return null
  return { name: agentNames.value[agentId] ?? activation?.startedByAgentName ?? '', text }
})

function openGameBoard(): void {
  canvasSplit.close()
  surfaces.close('people')
  gameSplit.open()
}

// One side surface at a time.
watch(() => canvasSplit.isOpen.value, (open) => {
  if (open) gameSplit.close()
})

// The board belongs to the round: when it ends, or the room moves on to a type that
// is known not to be a game, there is nothing left for it to show.
const gameRoundOver = computed(() => {
  const activation = activitiesStore.getActivation(chatroomId)
  if (!activation) return true
  return activation.activityType != null && readGameRules(activation.activityType) === null
})
watch(gameRoundOver, (over) => {
  if (over) gameSplit.close()
})

// Which surface the scrim is currently backing, and how far it reaches. Search
// dims only the feed it is scoped to (07-conversation.md:750); a compact rail
// overlay covers the composer as well, so its scrim has to reach the same
// content the panel does or the composer stays clickable behind a dimmed feed.
// At >=1280 the rails are persistent and never scrimmed.
const scrimSurface = computed<'search' | 'rail' | null>(() => {
  if (searchOpen.value) return 'search'
  if (isCompactDesktop.value && (agentsDrawerOpen.value || peopleDrawerOpen.value)) return 'rail'
  return null
})

// The two in-chat rail panels get the drawer's focus behaviour without the
// drawer's modality: focus moves in on open and Tab stays inside, but the
// document keeps scrolling (they cover only part of it) and restoration is the
// coordinator's, which is the only thing that can tell a close from a hand-off.
// Only in the compact band — below lg the same content is an SDrawer with its
// own trap, and at >=1280 these are persistent rails that must stay in the
// normal tab order.
const agentsPanelEl = useTemplateRef<ComponentPublicInstance>('agentsPanelEl')
const agentsPanelRef = computed(() => (agentsPanelEl.value?.$el as HTMLElement | null) ?? null)
const peoplePanelRef = useTemplateRef<HTMLElement>('peoplePanelEl')
const railTrapOptions = { lockScroll: false, restoreFocus: false } as const
const { trapTab: trapAgentsTab } = useFocusTrap(
  agentsPanelRef,
  () => isCompactDesktop.value && agentsDrawerOpen.value,
  railTrapOptions,
)
const { trapTab: trapPeopleTab } = useFocusTrap(
  peoplePanelRef,
  () => isCompactDesktop.value && peopleDrawerOpen.value,
  railTrapOptions,
)

// Tab containment for the compact overlay panels, bound on the panels rather
// than on window: at >=1280 the same elements are persistent rails, where
// trapping Tab would lock a keyboard user inside a column they never asked to
// enter. Escape is handled at window level below instead, because a surface can
// be dismissed from outside itself — search leaves the composer reachable.
//
// Attached imperatively rather than with `@keydown`, because gate #11's
// `no-static-element-interactions` rejects a key handler on a non-interactive
// element and a panel is exactly that: a container, not a control.
function bindTabTrap(
  el: Readonly<Ref<HTMLElement | null>>,
  trap: (e: KeyboardEvent) => void,
): void {
  const handler = (e: KeyboardEvent): void => {
    if (isCompactDesktop.value && e.key === 'Tab') trap(e)
  }
  watch(
    el,
    (next, prev) => {
      prev?.removeEventListener('keydown', handler)
      next?.addEventListener('keydown', handler)
    },
    { immediate: true },
  )
  onBeforeUnmount(() => el.value?.removeEventListener('keydown', handler))
}

bindTabTrap(agentsPanelRef, trapAgentsTab)
bindTabTrap(peoplePanelRef, trapPeopleTab)

// Escape dismisses whichever surface is active, restoring focus to the control
// that opened it.
function onWindowKeydown(e: KeyboardEvent): void {
  if (e.key !== 'Escape') return
  // Every true modal in this view -- the export dialog, the observation release
  // dialog, any SConfirmDialog -- teleports an `aria-modal` panel to <body> and
  // handles Escape itself, and that keypress still bubbles to window. Asking the
  // document whether one is open rather than naming them keeps this correct when
  // the next dialog is added; naming only `exportOpen` let Escape on the release
  // dialog also shut the observer rail it was opened from. An SDrawer matches
  // too, which is right: it emits its own close through the coordinator, so the
  // surface is already dismissed by the time this would have run.
  if (document.querySelector('[aria-modal="true"]')) return
  if (surfaces.active.value === null) return
  surfaces.close()
}

onMounted(() => window.addEventListener('keydown', onWindowKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onWindowKeydown))

function goBack(): void {
  const wsId = roomQuery.data.value?.workspace_id
  if (wsId) {
    router.push({ name: 'conversation.chatrooms', params: { workspaceId: wsId } })
  } else {
    router.back()
  }
}

function goSettings(): void {
  void router.push({ name: 'conversation.chatroom.settings', params: { chatroomId } })
}

async function onUpdateGuestDisplayName(requested: string): Promise<void> {
  const sessionId = guestSessionId.value
  if (!sessionId) return
  try {
    // The stored name is the normalised one; show that, not what was typed.
    const { display_name: name } = await updateGuestDisplayName(sessionId, requested)
    guestNameOverride.value = name === ownRosterName.value ? null : name
    void qc.invalidateQueries({ queryKey: convKeys.chatroomMembers(chatroomId) })
    // Update the hint so the welcome-back UI shows the new name
    const hint = readGuestHint(chatroomId)
    if (hint) writeGuestHint(chatroomId, { ...hint, display_name: name })
    toast.success(t('conversation.guest.displayNameUpdated'))
  } catch {
    toast.error(t('conversation.guest.displayNameUpdateFailed'))
  }
}

// One rule for every surface that names a sender (message author, search hit).
function senderLabel(senderType: string, senderId: string | null): string {
  if (!senderId) return senderType
  if (senderType === 'agent') return agentLabel(senderId)
  if (senderType === 'guest' && senderId === guestSessionId.value) {
    return guestViewerName.value || senderId.slice(0, 8)
  }
  if (senderType === 'user' || senderType === 'guest') return userNames.value[senderId] ?? senderId.slice(0, 8)
  return senderId.slice(0, 8)
}

function senderName(m: Message): string {
  return senderLabel(m.sender_type, m.sender_id)
}

async function copyMessage(m: Message): Promise<void> {
  if (!navigator.clipboard) {
    toast.error(t('conversation.chatroom.copyFailed'))
    return
  }
  try {
    await navigator.clipboard.writeText(m.content_md)
    toast.success(t('conversation.chatroom.copied'))
  } catch {
    toast.error(t('conversation.chatroom.copyFailed'))
  }
}

async function doSearch(): Promise<void> {
  searching.value = true
  try {
    await runSearch()
  } finally {
    searching.value = false
  }
}

function onSelectHit(hit: SearchHit): void {
  surfaces.close('search')
  // One tick so the row exists to scroll to. Not to clear the panel: it has a
  // leave transition, so it is still painted for --transition-normal after this
  // runs. Nothing depends on it being gone, because `scrollToMessage` centres
  // the target and the panel covers the top of the feed; an alignment change
  // there would need this to key off the transition's end instead.
  // A hit may reference a message that has not been paginated into the feed yet
  // — there is no "load-around" endpoint, so we tell the user rather than
  // scrolling to nothing.
  void nextTick(() => {
    if (!scrollToMessage(hit.message_id)) {
      toast.info(t('conversation.chatroom.searchJumpUnavailable'))
    }
  })
}

async function onLoadEarlier(): Promise<void> {
  const before = messages.value.length
  captureBeforePrepend()
  try {
    await loadEarlier()
    // Proof the trigger is not exhausted after all: a click that adds history
    // is the way back from a latch caused by a transient failure.
    if (messages.value.length > before) autoLoadExhausted = false
  } finally {
    // Unconditional: the capture disarms the arrival watch and the top trigger
    // until the restore rearms them, so a throw between the two would leave the
    // feed without a pill and without auto-pagination for the rest of the
    // session. `loadEarlierPage` swallows its own failures, but its retry arm
    // awaits `invalidateQueries` from inside a catch, which can reject.
    restoreAfterPrepend()
  }
}

// Scroll-based pagination (07-conversation.md:895). The button stays as the
// fallback the same line calls for; this is the half that was never built.
//
// Re-armed on every appearance of the row, because it is `v-if`-ed out while
// the first page is pending and for good once `hasOlderMessages` goes false --
// which is also what terminates the loop.
const loadEarlierRef = useTemplateRef<HTMLElement>('loadEarlierRef')
let disposeTopObserver: (() => void) | null = null

// The auto-trigger retires itself once a load stops making progress. A page that
// comes back entirely duplicates leaves the feed, the cursor and
// `hasOlderMessages` all unchanged, so the sentinel keeps intersecting and the
// same request would be reissued forever -- a loop a human clicking the button
// cannot produce.
//
// It latches on a swallowed failure too, because `loadEarlierPage` toasts most
// errors without throwing and an errored page is indistinguishable from an
// empty one here. That would otherwise disable scroll pagination for the whole
// session after one network blip, so `onLoadEarlier` un-latches it on any load
// that genuinely adds history -- which a click on the still-live button can do.
let autoLoadExhausted = false

async function autoLoadEarlier(): Promise<void> {
  const before = messages.value.length
  try {
    await onLoadEarlier()
  } catch {
    // Nothing to report: loadEarlierPage has already toasted whatever it could
    // diagnose. This exists so the observer callback, which cannot await, does
    // not turn a rejection into an unhandled one (the F-9 shape).
    autoLoadExhausted = true
    return
  }
  if (messages.value.length === before) autoLoadExhausted = true
}

watch(
  loadEarlierRef,
  (el) => {
    disposeTopObserver?.()
    disposeTopObserver = null
    if (!el) return
    disposeTopObserver = observeTop(el, () => {
      // `loadingOlder` is the re-entrancy guard: reaching the threshold again
      // while a page is still in flight must not start a second one.
      if (autoLoadExhausted || loadingOlder.value || !hasOlderMessages.value) return
      void autoLoadEarlier()
    })
  },
  // `post`, so the feed element the observer roots on is committed before the
  // observer is built. A `pre` flush would root it on the viewport instead,
  // which scrolls independently of the feed.
  { immediate: true, flush: 'post' },
)

onBeforeUnmount(() => {
  disposeTopObserver?.()
  disposeTopObserver = null
})

function openExport(): void {
  // Supersede any earlier job and any create still in flight, so neither can
  // render into the fresh configuration form (F-16, F-9).
  resetExport()
  exportOpen.value = true
}

// Reopening starts from a fresh form anyway, so a job left behind by closing
// would only keep polling unseen for up to the whole window.
function closeExport(): void {
  resetExport()
  exportOpen.value = false
}

function onExportSubmit(opts: ExportOptions): void {
  void runExport(opts)
}
</script>

<style scoped>
.chatroom {
  display: grid;
  /* Track 3 is the resize handle; the rail track reads its width from the
     custom property the view binds, falling back to the historical 200px when
     no width has been chosen (or when storage is unavailable). The 220px and
     10px literals are mirrored by AGENTS_RAIL_WIDTH / RAIL_HANDLE_WIDTH in the
     script, which is where the rail's ceiling is derived from.

     The centre track is `minmax(0, 1fr)` for the reason spelled out on
     `.chatroom--mobile` below: a bare `1fr` is floored at `min-content` and so
     is sized by its widest descendant rather than by the space available. It
     never bit here only because a desktop window is wide enough to hide it. */
  grid-template-columns: 220px minmax(0, 1fr) 10px var(--chatroom-rail-w, 200px);
  grid-template-rows: 48px 1fr auto auto;
  height: 100%;
  overflow: hidden;
  /* Containing block for the compact band's overlay panels. Nothing else
     positions against it: the pill and the search panel both resolve against
     .chatroom__feed, which is relative in its own right. */
  position: relative;
}

/* `.chatroom` is `tabindex="-1"` solely as the surface coordinator's focus
   fallback, so it is only ever focused programmatically and never reached by a
   Tab traversal. A viewport-sized ring around the whole room would read as a
   rendering fault rather than as feedback. Same exception, and the same reason,
   as `.app-shell__content:focus-visible`; both are listed in
   shared/styles/__tests__/focus-and-press.test.ts, which fails any suppression
   that is not. */
.chatroom:focus-visible {
  outline: none;
}

.chatroom__header {
  grid-column: 1 / -1;
  grid-row: 1;
}

.chatroom__agents {
  grid-column: 1;
  grid-row: 2 / -1;
}

.chatroom__feed {
  grid-column: 2;
  grid-row: 2;
  position: relative;
  min-height: 0;
  overflow: hidden;
}

.messages {
  height: 100%;
  overflow-y: auto;
  list-style: none;
  margin: 0;
  padding: var(--space-4);
  /* A flex column purely so the empty state below has a track to grow into.
     Ordinary items are block-level and size to content either way, and no item
     sets `flex`, so nothing else changes. */
  display: flex;
  flex-direction: column;
}

/* 07-conversation.md:1018 centres the empty state in the feed area. The height
   has to come from here: the item sizes to content, so SEmptyState centring
   itself would have nothing to distribute. Written so that a self-centring
   SEmptyState (the sibling dossier's F-30) still centres inside it. */
.chatroom__empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

/* Real-time list animations (§7.2 / §7.5): new messages slide in, deleted ones
   fade out. Initial-render items are NOT animated (no `appear`), so opening a
   busy room does not flush the whole backlog through the transition. */
.msg-enter-active {
  transition:
    opacity 200ms ease,
    transform 200ms ease;
}

.msg-leave-active {
  transition:
    opacity 150ms ease,
    transform 150ms ease;
}

.msg-enter-from {
  opacity: 0;
  transform: translateY(8px);
}

.msg-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

/* On send success the optimistic placeholder (a `pending-<uuid>` vnode key) is
   replaced by its persisted twin (the real id) at the same position — a key
   swap Vue animates as leave+enter. Drop the placeholder's leave transition so
   that swap reads as a single clean settle, not a cross-fade flash. */
.bubble-row--pending.msg-leave-active {
  transition: none;
}

@media (prefers-reduced-motion: reduce) {
  .msg-enter-active,
  .msg-leave-active,
  .chatroom--compact .chatroom__agents,
  .chatroom--compact .chatroom__presence {
    transition: none;
  }
}

.chatroom__guest-banner {
  grid-column: 2;
  margin: var(--space-2) var(--space-4) 0;
}

.chatroom__typing {
  grid-column: 2;
  grid-row: 3;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.chatroom__composer {
  grid-column: 2;
  grid-row: 4;
}

.chatroom__rail-handle {
  grid-column: 3;
  grid-row: 2 / -1;
}

/* Backdrop for whichever transient surface is active. A grid child rather than
   an inset overlay, so its extent is described by the same tracks the panels
   are: no second copy of the layout to keep in step.

   `--z-dropdown` minus one puts it under the panel it backs and over the feed.
   Neither .chatroom__feed nor .chatroom__presence creates a stacking context
   (both are `position: relative` at `z-index: auto`), so the search panel's own
   `--z-dropdown` still resolves against the same context and paints above. */
.chatroom__scrim {
  z-index: calc(var(--z-dropdown) - 1);
  /* 07-conversation.md:750 — the 0.2 dim, as one token rather than
     `--overlay-backdrop` under `opacity: 0.2`: those two multiply, and 0.45 at
     0.2 composites to 0.09, which does not read as a dim at all. Deliberately
     lighter than a modal backdrop even so, because the messages behind a search
     result have to stay legible; that is the point of a feed-scoped search. */
  background: var(--overlay-backdrop-inline);
  /* The token is a duration+easing shorthand already; appending an easing here
     produces two timing functions and the browser drops the declaration. */
  animation: chatroom-scrim-in var(--transition-normal);
}

/* Search is scoped to the feed it searches, so it dims the feed area only and
   leaves the composer live. */
.chatroom__scrim--search {
  grid-column: 2;
  grid-row: 2;
}

/* A compact rail overlay spans from below the header to the bottom of the
   window, so its scrim has to as well — otherwise the composer stays clickable
   under a panel that is meant to have taken over. */
.chatroom__scrim--rail {
  grid-column: 1 / -1;
  grid-row: 2 / -1;
}

.chatroom--mobile .chatroom__scrim--search,
.chatroom--compact .chatroom__scrim--search {
  grid-column: 1;
}

@keyframes chatroom-scrim-in {
  from {
    opacity: 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .chatroom__scrim {
    animation: none;
  }
}

.chatroom__presence {
  grid-column: 4;
  grid-row: 2 / -1;
  /* The same contract .chatroom__feed already has. A grid item defaults to
     `min-height: auto`, which refuses to shrink below its content: tall rail
     content therefore overflowed the grid and was clipped by .chatroom's
     `overflow: hidden`, with no scrollbar anywhere in the ancestry to reach it. */
  min-height: 0;
  overflow: hidden;
}

.chatroom__pill {
  position: absolute;
  bottom: 16px;
  left: 50%;
  transform: translateX(-50%);
}

/* Canvas split-pane: adds a 5th and 6th column (handle + canvas) to the grid.
   The canvas width is controlled via a CSS custom property set by the
   useCanvasSplitPane composable. The right rail (presence) hides when the
   canvas is open to keep the layout manageable. */
.chatroom--canvas-open {
  grid-template-columns: 220px minmax(0, 1fr) 6px minmax(300px, var(--canvas-w, 45%));
}

.chatroom--canvas-open .chatroom__presence {
  display: none;
}

.chatroom--canvas-open .chatroom__rail-handle {
  display: none;
}

.chatroom__canvas {
  grid-column: 4;
  grid-row: 1 / -1;
  min-height: 0;
  overflow: hidden;
}

.chatroom__canvas-handle {
  grid-column: 3;
  grid-row: 2 / -1;
  cursor: col-resize;
  background: var(--color-border);
  width: 6px;
  transition: background 0.15s;
}

.chatroom__canvas-handle:hover {
  background: var(--color-accent);
}

.chatroom--canvas-open .chatroom__typing,
.chatroom--canvas-open .chatroom__composer {
  grid-column: 2;
}

/* Canvas in compact layout: a two-column split (feed + canvas). */
.chatroom--compact.chatroom--canvas-open {
  grid-template-columns: minmax(0, 1fr) 6px minmax(300px, var(--canvas-w, 45%));
}

.chatroom--compact.chatroom--canvas-open .chatroom__feed,
.chatroom--compact.chatroom--canvas-open .chatroom__typing,
.chatroom--compact.chatroom--canvas-open .chatroom__composer {
  grid-column: 1;
}

.chatroom--compact.chatroom--canvas-open .chatroom__canvas {
  grid-column: 3;
}

.chatroom--compact.chatroom--canvas-open .chatroom__canvas-handle {
  grid-column: 2;
}

/* Compact desktop (1024-1279), per 07-conversation.md:238 and the worked block
   at :241-252: both rails collapse to toggleable overlay panels so the feed
   gets the full width. At 1024 the fixed chrome was 220 + 10 + 200 = 430px,
   leaving the feed under 600px with no way to reclaim any of it.

   The handle track goes with them (there is nothing to size when the rail is an
   overlay), which is the one thing the spec block predates.

   This band is entirely inside `isDesktop`; `.chatroom--tablet` below is
   `< BP.lg`. The two never apply together, which is what keeps the deferred
   768-1023 rail change (FU-6) from being made here by accident. */
.chatroom--compact {
  grid-template-columns: 1fr;
}

.chatroom--compact .chatroom__feed,
.chatroom--compact .chatroom__typing,
.chatroom--compact .chatroom__composer {
  grid-column: 1;
}

.chatroom--compact .chatroom__agents,
.chatroom--compact .chatroom__presence {
  /* `auto` matters: an absolutely positioned grid child with a definite grid
     placement resolves against that grid area instead of the container. */
  grid-column: auto;
  grid-row: auto;
  position: absolute;
  top: 48px;
  bottom: 0;
  width: 280px;
  z-index: var(--z-dropdown);
  background: var(--color-bg);
  box-shadow: var(--shadow-lg);
  visibility: hidden;
  transition:
    transform var(--transition-normal),
    visibility var(--transition-normal);
}

.chatroom--compact .chatroom__agents {
  left: 0;
  border-right: 1px solid var(--color-border);
  transform: translateX(-100%);
}

.chatroom--compact .chatroom__presence {
  right: 0;
  border-left: 1px solid var(--color-border);
  transform: translateX(100%);
}

.chatroom--compact .chatroom__panel--open {
  transform: translateX(0);
  visibility: visible;
}

/* Tablet (768-1023): 2-column — agents rail + feed. Presence is a drawer. */
.chatroom--tablet {
  grid-template-columns: 200px 1fr;
}

/* Mobile: single column; side panels become drawers. The grid shrinks by the
   keyboard overlap so the composer stays visible above the virtual keyboard. */
/* `minmax(0, 1fr)`, never a bare `1fr`. A `1fr` track's automatic minimum is
   `min-content`, so the single mobile column was sized by the widest thing in
   it rather than by the viewport: at 375px the header's name, live pill and
   three icon buttons gave it a 498px min-content width, the track grew to
   match, and `.chatroom`'s `overflow: hidden` then clipped the pill and the
   buttons off the right edge. The empty state's `max-width: 400px` overflowed
   for the same reason - it was measuring against a 498px column, not a 375px
   screen. */
.chatroom--mobile {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: 48px 1fr auto auto;
  height: calc(100% - var(--kb-inset, 0px));
}

.chatroom--mobile .chatroom__feed,
.chatroom--mobile .chatroom__typing,
.chatroom--mobile .chatroom__composer {
  grid-column: 1;
}
</style>
