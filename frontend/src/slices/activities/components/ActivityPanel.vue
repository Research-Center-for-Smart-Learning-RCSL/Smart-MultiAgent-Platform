<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError } from '@shared/errors'
import { SButton, SDraftDisclosureChip, SEmptyState, SLoadingSpinner, SSelect, STextarea } from '@shared/ui'
import { useSessionStore } from '@shared/stores/session'
import { guestSessionId, isGuestSession } from '@shared/transport'
import {
  endActivation,
  getActiveActivation,
  getOwnRoundSession,
  getRoomActivityType,
  listActivityTypes,
  setActivationCompletion,
  startActivation,
} from '../api'
import { useActivationProgress } from '../composables/useActivationProgress'
import { useDraftThrottle } from '../composables/useDraftThrottle'
import { useGroupProposal } from '../composables/useGroupProposal'
import { usePolicyRefusal } from '../composables/usePolicyRefusal'
import { useActivitiesStore } from '../stores/activities'
import {
  isProposalOpen,
  readGameRules,
  readGroupConsent,
  type ActivityType,
  type ActivityTypePublic,
} from '../types'
import ActivityCountdown from './ActivityCountdown.vue'
import ActivityHost from './ActivityHost.vue'
import GameStatusCard from './GameStatusCard.vue'
import GameSummary from './GameSummary.vue'
import GroupProposalCard from './GroupProposalCard.vue'
import SchemaForm from './SchemaForm.vue'

const props = defineProps<{
  chatroomId: string
  projectId?: string | undefined
  isCreator: boolean
  /** [R32.05]: some agent in this room may read what is typed here, and the room
   *  discloses it. Passed down from the host rather than read here — **the
   *  activities slice reads no chatroom state of its own** (gate #1's
   *  `SLICE_DEPS`), so the panel is told rather than asking. */
  draftsReadable?: boolean
}>()

const emit = defineEmits<{
  /** This worksheet's unsent contents, and its retraction ([R32.01]). Forwarded
   *  up to the chatroom host, which owns the socket; nothing here sends. */
  draft: [key: string, payload: unknown]
  draftClear: [key: string]
  /** Ask the chatroom host to open the game board. The board lives beside the feed,
   *  which only the host lays out, so the panel asks rather than renders it. */
  openBoard: []
}>()

const { t } = useI18n()
const { isPolicyRefusal, refusedFieldLabel } = usePolicyRefusal()
const session = useSessionStore()
// An anonymous guest has no `session.me` but is a full participant ([R30.26]).
const canDeclareDone = computed(() => !!session.me?.id || isGuestSession.value)
// The id the server knows this viewer by: a guest's is its guest session id,
// which is what a room group pins on its ballot ([R30.49]).
const viewerId = computed(() => (isGuestSession.value ? guestSessionId.value : (session.me?.id ?? null)))
const store = useActivitiesStore()
const types = ref<ActivityType[]>([])
const selectedTypeId = ref<string | null>(null)
// [R30.21]: optional, fixed for the round; the server owns the full rule.
const BRIEF_MAX = 200
const briefDraft = ref('')
const loading = ref(false)
const actionPending = ref(false)
const errorMessage = ref<string | null>(null)
// Fallback fetch when the activation carries no embedded type — a missed
// broadcast or a store reset (Q-1/AC-6). Keyed so a stale fetch for a since-
// ended activation is never rendered.
const fetchedType = ref<ActivityTypePublic | null>(null)
// The participant's own "I am finished" declaration for the current round; the
// facilitator's counts are the composable below. Per-activation, so it resets in
// the activation watcher.
const completed = ref(false)

const activation = computed(() => store.getActivation(props.chatroomId) ?? null)
// The last game's result, once its round is over and nothing else has started.
const finishedGame = computed(() => (activation.value ? null : store.getFinishedGame(props.chatroomId)))
const { progress } = useActivationProgress({
  chatroomId: () => props.chatroomId,
  isCreator: () => props.isCreator,
  activationId: () => activation.value?.id ?? null,
  startedByUserId: () => activation.value?.startedByUserId ?? null,
  viewerUserId: () => session.me?.id ?? null,
})
const activeType = computed(() => activation.value?.activityType ?? fetchedType.value)
// A game type is answered on the board, not on a worksheet, and has no group mode.
const gameRules = computed(() => readGameRules(activeType.value))

// ---- group mode ([R30.40], [R30.41]) ---------------------------------------
// Two conditions, both server-sourced and both necessary: the TYPE declares a
// consent fraction, and the SERVER says this caller belongs to a group bound to
// this room. Either alone would show a picker that cannot produce a submission
// — a group task to a student in no group, or a group vote on a personal one.

const consent = computed(() => readGroupConsent(activeType.value?.group_config))
const group = useGroupProposal({
  chatroomId: () => props.chatroomId,
  activationId: () => (consent.value ? (activation.value?.id ?? null) : null),
  activityTypeId: () => activation.value?.activityTypeId ?? null,
  viewerUserId: () => viewerId.value,
  isCreator: () => props.isCreator,
})
// Three states, not two. Until the server has answered for this round, whether
// this caller submits with a group is UNKNOWN — and showing the individual
// worksheet meanwhile invites them to type an answer into a surface that is
// about to be replaced. `groupModePending` is that gap; the read failing is
// shown as a failure rather than silently becoming "no group".
const isGroupMode = computed(
  () => !!consent.value && group.roundResolved.value && group.canPropose.value,
)
const groupModePending = computed(() => !!consent.value && !group.roundResolved.value)
const groupOptions = computed(() =>
  group.eligibleGroups.value.map((g) => ({ value: g.id, label: g.name })),
)
const selectedGroupId = ref<string | null>(null)

// A caller in exactly one group is the ordinary classroom shape, and asking
// them to pick from a list of one is a click that carries no decision.
watch(
  groupOptions,
  (options) => {
    if (options.length === 1) selectedGroupId.value = options[0]!.value
    else if (!options.some((o) => o.value === selectedGroupId.value)) selectedGroupId.value = null
  },
  { immediate: true },
)

function onProposalSubmit(payload: Record<string, unknown>): void {
  if (!selectedGroupId.value) return
  cancelGroupDraft()
  emitDraftClear()
  void group.propose(selectedGroupId.value, payload)
}

// ---- draft reporting for the group-proposal form ([R32.01]) -----------------
// The individual worksheet reports through `ActivityHost`, which owns its own
// throttle. The group path renders `SchemaForm` directly, so the same throttle
// has to exist here — this is a second worksheet surface that the dossier's Q-1
// predates, taken into scope deliberately rather than left silently unreported.
//
// It is reported under the activity TYPE key, exactly like the individual
// worksheet, so the read-time consent gate ([R32.04]) applies to it unchanged: a
// group task whose type agents may not see has no readable draft either.

function draftKey(): string | null {
  return activeType.value?.key ?? null
}

// The key is resolved when the window closes, which is the risky end of the choice
// rather than the safe one: the pending values belong to the round that was running
// when they were typed, while `draftKey()` answers for whatever round is running
// now. What keeps those the same round is `cancelGroupDraft()` in the activation
// watcher below — it drops the pending values before the new round takes effect.
// Remove that cancel and this reports one round's answers under another round's
// key, and therefore under another type's consent gate.
const { report: onGroupDraftChange, cancel: cancelGroupDraft } = useDraftThrottle<
  Record<string, unknown>
>((values) => {
  const key = draftKey()
  if (key) emit('draft', key, values)
})

function emitDraftClear(): void {
  const key = draftKey()
  if (key) emit('draftClear', key)
}

function onHostDraft(payload: unknown): void {
  const key = draftKey()
  if (key) emit('draft', key, payload)
}

// Any settled proposal can be put away for a new one. A teacher may still run
// several rounds in one activation (the CRAT pack now starts one per puzzle, but
// a hand-run class need not), so an accepted answer closes the round, not the
// activity; the card labels that button as the next round's so it is not read as
// a second try at the same one.
const canProposeAgain = computed(() => {
  const shown = group.visibleProposal.value
  return !!shown && !isProposalOpen(shown.status)
})

// Re-read the open proposal at call time rather than closing over the render's
// value: a broadcast can resolve it between paint and click, and a non-null
// assertion there would throw where nothing catches.
function onVote(approve: boolean): void {
  const open = group.openProposal.value
  if (open) void group.vote(open.id, approve)
}

function onWithdraw(): void {
  const open = group.openProposal.value
  if (open) void group.withdraw(open.id)
}
// A project's usable set can hold its own type and an opted-in platform type
// under one key ([R30.02]), and `name` alone leaves those two indistinguishable
// here. The value is already the id, so starting the right one is possible —
// what was missing was any way to tell which is which. SSelect renders plain
// string labels, so the marker is a suffix rather than the SBadge the types
// table uses.
const typeOptions = computed(() =>
  types.value.map((activityType) => ({
    value: activityType.id,
    label:
      activityType.scope === 'platform'
        ? t('activities.panel.platformTypeOption', { name: activityType.name })
        : activityType.name,
  })),
)

async function hydrate(): Promise<void> {
  loading.value = true
  errorMessage.value = null
  try {
    const active = await getActiveActivation(props.chatroomId)
    if (store.getActivation(props.chatroomId) !== undefined) return
    if (active) store.setActivation(props.chatroomId, active)
    else store.clearActivation(props.chatroomId)
  } catch (err) {
    errorMessage.value = err instanceof ApiError ? err.message : t('activities.panel.loadFailed')
  } finally {
    loading.value = false
  }
}

async function loadTypes(projectId: string | undefined): Promise<void> {
  // Facilitator-only surface (the start dropdown, `v-if="isCreator"` below); the
  // participant path never reads `types` (Q-1/AC-2). Not requested for anyone
  // else, since the listing is a project read a guest or a bare org member in an
  // org-open room is refused ([R5.07]).
  if (!projectId || !props.isCreator) return
  try {
    types.value = await listActivityTypes(projectId)
  } catch (err) {
    errorMessage.value = err instanceof ApiError ? err.message : t('activities.panel.loadFailed')
  }
}

// Generation-guarded like the reconnect resync in useChatroomSocket: two
// fallback fetches can overlap when the activation changes twice in quick
// succession, and a slower earlier one must not clobber a fresher result.
let typeFetchGeneration = 0

async function ensureActiveTypeLoaded(): Promise<void> {
  const act = activation.value
  if (!act || act.activityType) {
    fetchedType.value = null
    return
  }
  if (fetchedType.value?.id === act.activityTypeId) return
  const generation = ++typeFetchGeneration
  try {
    const fetched = await getRoomActivityType(props.chatroomId, act.activityTypeId)
    if (generation !== typeFetchGeneration) return
    fetchedType.value = fetched
    errorMessage.value = null
  } catch (err) {
    if (generation !== typeFetchGeneration) return
    fetchedType.value = null
    errorMessage.value = err instanceof ApiError ? err.message : t('activities.panel.loadFailed')
  }
}

/** A translated refusal for the platform activity policy, or null.
 *
 *  The backend's `detail` already names the offending field, but as untranslated
 *  English prose and without saying who can fix it. A facilitator hits this at
 *  class time, so the message has to be actionable: which switch, and that only a
 *  Project Owner can change it ([R30.30]). The field arrives as a structured
 *  problem member so the copy can be translated rather than echoed — including
 *  the field name itself, which `refusedFieldLabel` maps to the label this UI
 *  already shows for that switch. */
function policyRefusalMessage(err: unknown): string | null {
  if (!isPolicyRefusal(err)) return null
  const field = refusedFieldLabel(err)
  return field
    ? t('activities.panel.policyRefusedField', { field })
    : t('activities.panel.policyRefused')
}

async function startForRoom(): Promise<void> {
  if (!selectedTypeId.value) return
  actionPending.value = true
  errorMessage.value = null
  try {
    const brief = briefDraft.value.trim()
    store.setActivation(
      props.chatroomId,
      await startActivation(props.chatroomId, {
        activity_type_id: selectedTypeId.value,
        ...(brief ? { brief } : {}),
      }),
    )
    briefDraft.value = ''
  } catch (err) {
    errorMessage.value = policyRefusalMessage(err) ?? (
      err instanceof ApiError ? err.message : t('activities.panel.startFailed')
    )
  } finally {
    actionPending.value = false
  }
}

async function endForRoom(): Promise<void> {
  if (!activation.value) return
  // Read the id before awaiting: the room socket's `activity.activation.ended`
  // can clear the activation before this request resolves, and reading it
  // afterwards threw, reporting a successful end as a failure.
  const activationId = activation.value.id
  actionPending.value = true
  errorMessage.value = null
  try {
    await endActivation(props.chatroomId, activationId)
    store.clearActivation(props.chatroomId, activationId)
  } catch (err) {
    errorMessage.value = err instanceof ApiError ? err.message : t('activities.panel.endFailed')
  } finally {
    actionPending.value = false
  }
}

/** Declare finished, or undo it. Reversible on purpose: a mis-click must not
 *  cost a participant the rest of the lesson, and answering again clears the
 *  declaration server-side anyway ([R30.22]). */
async function toggleCompleted(): Promise<void> {
  const act = activation.value
  if (!act) return
  const next = !completed.value
  actionPending.value = true
  errorMessage.value = null
  try {
    const updated = await setActivationCompletion(props.chatroomId, act.id, next)
    completed.value = updated.completed_at !== null
  } catch (err) {
    errorMessage.value = err instanceof ApiError ? err.message : t('activities.panel.markDoneFailed')
  } finally {
    actionPending.value = false
  }
}

/** Seed the participant's own declaration for the round now in force.
 *
 *  The client holds no session id, so without this read the toggle would render
 *  "not done" for someone who had already declared themselves finished — every
 *  reload, every rail-tab remount. Guarded on the activation the read was issued
 *  for, so a slower read for a round that has since ended cannot clobber it. */
async function loadOwnDeclaration(): Promise<void> {
  const act = activation.value
  if (!act) return
  try {
    const own = await getOwnRoundSession(props.chatroomId, act.id)
    if (activation.value?.id !== act.id) return
    completed.value = own?.completed_at != null
  } catch {
    // The toggle stays at its default. Harmless and self-correcting: declaring
    // again is a server-side no-op whose response carries the real state, which
    // is what `toggleCompleted` writes back.
  }
}

// On the creator bit too: it can settle after the project id does.
watch(
  () => [props.projectId, props.isCreator] as const,
  ([projectId]) => loadTypes(projectId),
  { immediate: true },
)
watch(activation, (next, previous) => {
  if (!next || (previous && next.id !== previous.id)) completed.value = false
  // A round that ended or changed takes its draft with it: the worksheet on
  // screen is about to be replaced, and leaving the entry would let an agent read
  // an answer to a question the room has moved on from. Keyed on the PREVIOUS
  // round's type, which is the entry that actually exists.
  cancelGroupDraft()
  if (previous && (!next || next.id !== previous.id)) {
    const key = previous.activityType?.key ?? fetchedType.value?.key ?? null
    if (key) emit('draftClear', key)
  }
  void ensureActiveTypeLoaded()
  void loadOwnDeclaration()
}, { immediate: true })
onMounted(() => {
  if (store.getActivation(props.chatroomId) === undefined) void hydrate()
})
onBeforeUnmount(() => {
  // AC-4's unmount half for the group path; `ActivityHost` owns its own.
  cancelGroupDraft()
  emitDraftClear()
})
</script>

<template>
  <section class="activity-panel">
    <p
      v-if="errorMessage"
      class="activity-panel__error"
      role="alert"
    >
      {{ errorMessage }}
    </p>

    <GameSummary
      v-if="finishedGame"
      :summary="finishedGame.summary"
      :title="t('activities.game.lastGameTitle')"
      :end-line="t(`activities.game.finished.${finishedGame.endReason ?? 'ended'}`)"
      data-testid="game-last-result"
    />

    <template v-if="activation">
      <!-- Named to everyone, not just the facilitator ([R30.37]): an agent bound
           to a room is already named on every message it sends, so this discloses
           nothing new — and a round nobody can attribute is worse. -->
      <p
        v-if="activation.startedByAgentName"
        class="activity-panel__initiator"
      >
        {{ t('activities.panel.startedByAgent', { agent: activation.startedByAgentName }) }}
      </p>
      <p class="activity-panel__name">
        {{ activeType?.name ?? t('activities.panel.active') }}
      </p>
      <!-- Agent-written text: interpolated, never v-html. -->
      <p
        v-if="activation.brief"
        class="activity-panel__brief"
        data-testid="activity-brief"
      >
        {{ activation.brief }}
      </p>
      <ActivityCountdown
        v-if="activation.deadlineAt"
        :deadline-at="activation.deadlineAt"
      />
      <!-- AC-11. Rendered beside the worksheet's own title rather than at the
           panel root, so it sits with the thing it is about. Shown on the group
           path too: a proposal is typed by one person before anyone has agreed
           to it, which is if anything a stronger reason to say so. -->
      <!-- Downward is a UX choice, not a clipping fix (the teleported tooltip
           clips nowhere): the chip sits near the panel's top edge, and an
           upward bubble would float over the chatroom header rather than over
           the worksheet it describes. -->
      <SDraftDisclosureChip
        v-if="draftsReadable"
        class="activity-panel__draft-chip"
        placement="bottom"
      />
      <p
        v-if="isCreator && progress"
        class="activity-panel__progress"
      >
        {{ t('activities.panel.progress', { completed: progress.completed, working: progress.in_progress }) }}
      </p>
      <!-- The round's group state has not come back yet. Neither worksheet is
           the right one to show, so show neither. -->
      <template v-if="activeType && groupModePending">
        <p
          v-if="group.errorMessage.value"
          class="activity-panel__error"
          role="alert"
        >
          {{ group.errorMessage.value }}
        </p>
        <SButton
          v-if="group.errorMessage.value"
          variant="secondary"
          :loading="group.loading.value"
          data-testid="group-retry"
          @click="group.refresh()"
        >
          {{ t('activities.group.retry') }}
        </SButton>
        <SLoadingSpinner v-else />
      </template>

      <!-- Group mode: the answer is the GROUP's, so there is no personal
           "I am finished" toggle here — the submission belongs to a subject
           this participant is only part of ([R30.39]). -->
      <template v-else-if="activeType && isGroupMode">
        <p class="activity-panel__group-note">
          {{ t('activities.group.intro') }}
        </p>
        <p
          v-if="group.errorMessage.value"
          class="activity-panel__error"
          role="alert"
        >
          {{ group.errorMessage.value }}
        </p>
        <!-- Shown through the settled state too, not just while open: the
             student who cast the deciding vote has to be told their group's
             answer went in, and a blank form returning in its place would invite
             a second proposal the database does not stop. -->
        <GroupProposalCard
          v-if="group.visibleProposal.value"
          :proposal="group.visibleProposal.value"
          :group-name="group.groupName(group.visibleProposal.value.member_group_id)"
          :my-vote="group.myVote.value"
          :is-proposer="group.isProposer.value"
          :pending="group.pending.value"
          :can-vote="!!viewerId"
          :can-retry="canProposeAgain"
          @vote="(approve) => onVote(approve)"
          @withdraw="onWithdraw"
          @retry="group.dismissSettled()"
        />
        <template v-else>
          <SSelect
            v-if="groupOptions.length > 1"
            v-model="selectedGroupId"
            :options="groupOptions"
            :placeholder="t('activities.group.selectGroup')"
            :disabled="group.pending.value"
          />
          <!-- Keyed on the round so a new puzzle always starts empty, even when
               end and start arrive in one turn and the type is unchanged. -->
          <SchemaForm
            :key="activation.id"
            :schema="activeType.payload_schema"
            :submitting="group.pending.value"
            :disabled="!selectedGroupId"
            :submit-label="t('activities.group.propose')"
            @submit="onProposalSubmit"
            @change="onGroupDraftChange"
          />
        </template>
      </template>

      <!-- A game round: the way into the board, which states the rules itself. No
           worksheet and no "I am finished" toggle, since a game is not answered by
           submitting. -->
      <GameStatusCard
        v-else-if="activeType && gameRules"
        @open="emit('openBoard')"
      />

      <template v-else-if="activeType">
        <!-- Answering again retracts the declaration server-side ([R30.22]), so
             the toggle has to follow or it shows the wrong label and costs the
             participant two clicks to re-declare. -->
        <ActivityHost
          :key="activation.id"
          :chatroom-id="chatroomId"
          :activity-type="activeType"
          :session-id="null"
          :subject-user-id="session.me?.id ?? null"
          @submitted="completed = false"
          @draft="onHostDraft"
          @draft-clear="emitDraftClear"
        />
        <SButton
          variant="secondary"
          :loading="actionPending"
          :disabled="!canDeclareDone"
          @click="toggleCompleted"
        >
          {{ completed ? t('activities.panel.markDoneUndo') : t('activities.panel.markDone') }}
        </SButton>
      </template>
      <SButton
        v-if="isCreator"
        variant="danger"
        :loading="actionPending"
        @click="endForRoom"
      >
        {{ t('activities.panel.end') }}
      </SButton>
    </template>

    <template v-else-if="isCreator">
      <SSelect
        v-model="selectedTypeId"
        :options="typeOptions"
        :placeholder="t('activities.panel.selectType')"
        :disabled="loading || !projectId"
      />
      <label
        class="activity-panel__brief-label"
        for="activity-panel-brief"
      >
        {{ t('activities.panel.briefLabel') }}
      </label>
      <STextarea
        id="activity-panel-brief"
        v-model="briefDraft"
        :rows="2"
        :maxlength="BRIEF_MAX"
        :placeholder="t('activities.panel.briefPlaceholder')"
        :disabled="loading || !projectId"
      />
      <SButton
        variant="primary"
        :loading="actionPending"
        :disabled="!selectedTypeId"
        @click="startForRoom"
      >
        {{ t('activities.panel.startForRoom') }}
      </SButton>
    </template>

    <SEmptyState
      v-else
      :title="t('activities.panel.inactiveTitle')"
      :text="t('activities.panel.inactiveText')"
    />
  </section>
</template>

<style scoped>
.activity-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3);
  /* Owns its scroll region, like its two rail siblings (ChatroomPresence,
     ObserverPanel). A worksheet is routinely taller than the rail. */
  height: 100%;
  overflow-y: auto;
}
.activity-panel__name {
  margin: 0;
  font-weight: var(--weight-semibold);
}
.activity-panel__brief {
  margin: 0;
  white-space: pre-line;
  overflow-wrap: anywhere;
}
.activity-panel__brief-label {
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.activity-panel__draft-chip {
  align-self: flex-start;
}
.activity-panel__initiator {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.activity-panel__progress {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.activity-panel__group-note {
  margin: 0;
  font-size: var(--font-size-sm);
  color: var(--color-muted);
}
.activity-panel__error {
  margin: 0;
  color: var(--color-danger);
  font-size: var(--font-size-sm);
}
</style>
