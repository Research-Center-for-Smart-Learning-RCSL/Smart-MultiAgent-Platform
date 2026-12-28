// Thin use-case-shaped wrappers over the generated @shared/api-client services
// (R24.13). The request/response shapes come from the generated client; auth and
// session behavior (bearer token, silent 401 refresh, problem+json -> typed
// ApiError/ValidationError) come from shared/transport/axios.ts's instrumentation
// of the bare axios singleton the generated client calls into — callers still
// branch on `err instanceof ApiError`, never on a raw AxiosError. Every function
// resolves to the response body directly and keeps its slice-local return type
// (the slice's hand-rolled types encode refinements the generated client cannot
// express: the discriminated ReleaseTarget, RagSource[] in Message.metadata).

import {
  AgentsService,
  AttachmentsService,
  ChatroomsService,
  ExportsService,
  GuestsService,
  MessagesService,
  ObservationsService,
  SearchService,
  WorkspacesService,
} from '@shared/api-client'
import { asBinaryFormField, http } from '@shared/transport'
import type {
  ActivityTimeLimitItem,
  AgentLabelOut,
  AgentNameOut,
  ChatroomMemberOut,
  ClassStartOut,
  ClassStartPatchIn,
  GuestBanOut,
  GuestDisplayNameOut,
  MessageOut,
  ObservationOut,
  RoomWakeupOut,
  RoomWakeupPatchIn,
  RoomWakeupResetIn,
} from '@shared/api-client'
import type { AgentBubbleColor } from '../utils/agentBubbleColors'
import { agentsApi, type Agent } from '@slices/agents'
import type { ApprovalWithVotes } from '@shared/types/workflow'
import type {
  Attachment,
  AttachmentDownload,
  Chatroom,
  ChatroomAgentRole,
  ExportStatus,
  Message,
  Observation,
  ObservationBlock,
  ReleaseTarget,
  SearchResponse,
  Workspace,
} from '../types'

// ---- workspaces ----------------------------------------------------------

export async function listWorkspaces(projectId: string): Promise<Workspace[]> {
  return WorkspacesService.listWorkspacesApiProjectsProjectIdWorkspacesGet({ projectId })
}

export async function createWorkspace(
  projectId: string,
  payload: { name: string },
): Promise<Workspace> {
  // Backend returns WorkspaceCreatedOut (Workspace + default_chatroom_id); the
  // extra field is unused by callers, so the narrower Workspace return stands.
  return WorkspacesService.createWorkspaceApiProjectsProjectIdWorkspacesPost({
    projectId,
    requestBody: payload,
  })
}

export async function getWorkspace(workspaceId: string): Promise<Workspace> {
  return WorkspacesService.readWorkspaceApiWorkspacesWorkspaceIdGet({ workspaceId })
}

export async function deleteWorkspace(workspaceId: string): Promise<void> {
  await WorkspacesService.deleteWorkspaceApiWorkspacesWorkspaceIdDelete({ workspaceId })
}

// Phase 4α (R11.10) — Project-Owner-gated wide-layer Concept Map privacy opt-in.
export async function setWorkspaceConceptMapEnabled(
  workspaceId: string,
  enabled: boolean,
): Promise<{ workspace_id: string; concept_map_enabled: boolean }> {
  return WorkspacesService.setConceptMapEnabledApiWorkspacesWorkspaceIdConceptMapEnabledPut({
    workspaceId,
    requestBody: { enabled },
  })
}

// ---- chatrooms -----------------------------------------------------------

export async function listChatrooms(workspaceId: string): Promise<Chatroom[]> {
  return ChatroomsService.listChatroomsApiWorkspacesWorkspaceIdChatroomsGet({ workspaceId })
}

export async function createChatroom(
  workspaceId: string,
  payload: Partial<Chatroom> & { name: string },
): Promise<Chatroom> {
  return ChatroomsService.createChatroomApiWorkspacesWorkspaceIdChatroomsPost({
    workspaceId,
    requestBody: payload,
  })
}

export async function patchChatroom(
  chatroomId: string,
  version: number,
  patch: Partial<Chatroom>,
): Promise<Chatroom> {
  return ChatroomsService.patchChatroomApiChatroomsChatroomIdPatch({
    chatroomId,
    ifMatch: String(version),
    requestBody: patch,
  })
}

export async function getChatroom(chatroomId: string): Promise<Chatroom> {
  return ChatroomsService.readChatroomApiChatroomsChatroomIdGet({ chatroomId })
}

export async function deleteChatroom(chatroomId: string): Promise<void> {
  await ChatroomsService.deleteChatroomApiChatroomsChatroomIdDelete({ chatroomId })
}

export async function getGuestLink(
  chatroomId: string,
): Promise<{ url: string }> {
  return ChatroomsService.readGuestLinkApiChatroomsChatroomIdGuestLinkGet({ chatroomId })
}

// ---- guest moderation ([R13.07a], [R6.12]) -------------------------------
// Matrix row 18 (owners, admins); everyone else is refused server-side.

export async function rotateGuestLink(chatroomId: string): Promise<{ url: string }> {
  return ChatroomsService.rotateGuestLinkApiChatroomsChatroomIdGuestLinkRotatePost({ chatroomId })
}

export async function removeGuest(chatroomId: string, guestSessionId: string, ban: boolean): Promise<void> {
  await ChatroomsService.removeGuestApiChatroomsChatroomIdGuestsGuestSessionIdRemovePost({
    chatroomId,
    guestSessionId,
    requestBody: { ban },
  })
}

export async function listGuestBans(chatroomId: string): Promise<GuestBanOut[]> {
  return ChatroomsService.listGuestBansApiChatroomsChatroomIdGuestBansGet({ chatroomId })
}

export async function unbanGuest(chatroomId: string, banId: string): Promise<void> {
  await ChatroomsService.unbanGuestApiChatroomsChatroomIdGuestBansBanIdDelete({ chatroomId, banId })
}

// ---- member-group bindings (section 13.2a) --------------------------------
// Which of the parent project's member groups this room admits. Reading and
// writing both require capability #14, so these are manager-only surfaces.

export async function listChatroomMemberGroups(chatroomId: string): Promise<string[]> {
  const out = await ChatroomsService.listChatroomMemberGroupsApiChatroomsChatroomIdMemberGroupsGet({
    chatroomId,
  })
  return out.member_group_ids
}

/** Replace the binding set. The API takes the whole set, not a delta, so two
 *  concurrent editors cannot each apply half of their intent. */
export async function setChatroomMemberGroups(
  chatroomId: string,
  memberGroupIds: string[],
): Promise<string[]> {
  const out = await ChatroomsService.setChatroomMemberGroupsApiChatroomsChatroomIdMemberGroupsPut({
    chatroomId,
    requestBody: { member_group_ids: memberGroupIds },
  })
  return out.member_group_ids
}

// ---- chatroom agent bindings ---------------------------------------------
// A chatroom binds agents from its parent project. Chatrooms carry only a
// `workspace_id`, so the settings UI resolves workspace → project via
// `getWorkspace`, lists that project's agents, and toggles bindings here.

// F-16: sent explicitly, because the generated client's default is 100 and past
// that row the binding UI silently lost agents — nothing in the response says it
// was cut. 500 is the server's own ceiling (`PaginationParams`), so this raises
// the reachable set as far as one request can rather than removing the case.
const AGENT_PAGE_SIZE = 500

/** The full agent records the binding UI edits; editors only (matrix row 28). For a
 *  label, use {@link listProjectAgentNames} — see there for why the two are separate. */
export async function listProjectAgents(projectId: string): Promise<Agent[]> {
  return AgentsService.listProjectAgentsApiProjectsProjectIdAgentsGet({
    projectId,
    limit: AGENT_PAGE_SIZE,
  })
}

/** `[{id, name}]` for the project's live agents (FU-12).
 *
 *  The chatroom builds an id→name map on every room open, and it was building it
 *  out of the full listing — whose `AgentOut` carries `system_prompt`, bounded at
 *  100k characters. A project near the pagination ceiling therefore turned
 *  opening a room into a multi-megabyte response for two fields per row, on the
 *  critical path. This route returns the same rows in the same order, projected
 *  server-side, so the page size above is affordable here.
 *
 *  Soft-deleted agents are absent from both, by design: the panel renders its own
 *  unknown-agent label rather than the listing growing with every deletion.
 */
export async function listProjectAgentNames(projectId: string): Promise<AgentNameOut[]> {
  // The agents slice owns this read; one wrapper, so the page size cannot drift.
  return agentsApi.listNames(projectId)
}

/** `[{agent_id, name}]` for the agents the room's history shows: past authors,
 *  bound or not, deleted or not, and observers a release disclosed. Readable by
 *  every room participant, guests included. An id with no stored name is absent.
 */
export async function listChatroomAgentLabels(chatroomId: string): Promise<AgentLabelOut[]> {
  return ChatroomsService.listChatroomAgentLabelsApiChatroomsChatroomIdAgentLabelsGet({ chatroomId })
}

// `role` is present only for the room creator (R28.10) — never default it
// client-side; its absence means "you are not told". `may_control_activities` and
// `activity_type_allowlist` are creator-only on exactly the same terms ([R30.37]).
export interface BoundAgentRef {
  bubble_color?: AgentBubbleColor | null
  agent_id: string
  role?: ChatroomAgentRole
  may_control_activities?: boolean
  activity_type_allowlist?: string[]
  // Live draft reading ([R32.03]), creator-only on the same terms again.
  may_read_drafts?: boolean
  // Game seats ([R30.58]), creator-only.
  plays_games?: boolean
  may_read_canvas?: boolean
  may_write_canvas?: boolean
  // [R34.01], creator-only.
  classroom_role?: ClassroomRole
  // For every room participant, guests included: a guest cannot read the
  // project's agent-name list, and needs the name to label and @-mention.
  name?: string
}

export async function listChatroomAgents(
  chatroomId: string,
): Promise<BoundAgentRef[]> {
  const refs = await ChatroomsService.listChatroomAgentsApiChatroomsChatroomIdAgentsGet({
    chatroomId,
  })
  // Generated AgentRef fields are `... | null`; the BoundAgentRef ones are
  // optional and never null (absence, not null, is the "you are not the creator"
  // signal). `may_control_activities` is compared against null rather than
  // truth-tested, because `false` is a real answer a creator gets and dropping it
  // would render an ungranted binding as "you are not told".
  return refs.map((r) => ({
    agent_id: r.agent_id,
    ...(r.bubble_color ? { bubble_color: r.bubble_color } : {}),
    ...(r.name ? { name: r.name } : {}),
    ...(r.role ? { role: r.role } : {}),
    ...(r.plays_games != null ? { plays_games: r.plays_games } : {}),
    ...(r.may_control_activities != null
      ? { may_control_activities: r.may_control_activities }
      : {}),
    ...(r.activity_type_allowlist != null
      ? { activity_type_allowlist: r.activity_type_allowlist }
      : {}),
    // Compared against null for the same reason `may_control_activities` is:
    // `false` is a real answer a creator gets, and truth-testing it would render
    // an ungranted binding as "you are not told".
    ...(r.may_read_drafts != null ? { may_read_drafts: r.may_read_drafts } : {}),
    ...(r.may_read_canvas != null ? { may_read_canvas: r.may_read_canvas } : {}),
    ...(r.may_write_canvas != null ? { may_write_canvas: r.may_write_canvas } : {}),
    ...(r.classroom_role != null ? { classroom_role: r.classroom_role } : {}),
  }))
}

/** Grant or revoke one bound agent's activity start/end authority ([R30.37]).
 *
 *  Room-creator gated server-side. `activityTypeIds` must name at least one type
 *  when granting (422 otherwise, matching the DB CHECK); on a revoke it is
 *  ignored, and the server keeps the stored allowlist so the selection survives a
 *  re-grant. */
export async function setChatroomAgentActivityControl(
  chatroomId: string,
  agentId: string,
  granted: boolean,
  activityTypeIds: string[],
): Promise<void> {
  await ChatroomsService.patchChatroomAgentActivityControlApiChatroomsChatroomIdAgentsAgentIdActivityControlPatch(
    {
      chatroomId,
      agentId,
      requestBody: { granted, activity_type_ids: activityTypeIds },
    },
  )
}

/** Grant or revoke one bound agent's live-draft reading ([R32.03]).
 *
 *  Creator-only server-side, like the activity grant above and for a stronger
 *  reason: what this hands out is the ability to read text the people in the room
 *  have not chosen to send. There is no allowlist — what a granted agent may
 *  actually read is decided per call by the activity type's own consent setting
 *  and the platform payload policy ([R32.04]). */
export async function setChatroomAgentDraftAccess(
  chatroomId: string,
  agentId: string,
  granted: boolean,
): Promise<void> {
  await ChatroomsService.patchChatroomAgentDraftAccessApiChatroomsChatroomIdAgentsAgentIdDraftAccessPatch(
    {
      chatroomId,
      agentId,
      requestBody: { granted },
    },
  )
}

/** Seat or unseat one bound agent in this room's game rounds ([R30.58]).
 *  Creator-only server-side; refused for an observer binding. */
export async function setChatroomAgentGameSeat(
  chatroomId: string,
  agentId: string,
  playsGames: boolean,
): Promise<void> {
  await ChatroomsService.patchChatroomAgentGameSeatApiChatroomsChatroomIdAgentsAgentIdGameSeatPatch({
    chatroomId,
    agentId,
    requestBody: { plays_games: playsGames },
  })
}

export type ClassroomRole = 'none' | 'teacher' | 'peer' | 'analyst'

/** Set one binding's classroom role ([R34.01]). Creator-only server-side. */
export async function setChatroomAgentClassroomRole(
  chatroomId: string,
  agentId: string,
  classroomRole: ClassroomRole,
): Promise<void> {
  await ChatroomsService.patchChatroomAgentClassroomRoleApiChatroomsChatroomIdAgentsAgentIdClassroomRolePatch(
    { chatroomId, agentId, requestBody: { classroom_role: classroomRole } },
  )
}

/** Report alerts the creator has just seen on an open, visible surface ([R34.02]). */
export async function recordAlertViews(
  chatroomId: string,
  observationIds: string[],
  via: 'panel' | 'dashboard',
): Promise<void> {
  await ObservationsService.recordAlertViewsApiChatroomsChatroomIdObservationsViewedPost({
    chatroomId,
    requestBody: { observation_ids: observationIds, via },
  })
}

/** Grant or revoke one bound agent's canvas reading ([R13.47]).
 *
 *  Creator-only server-side. No allowlist. */
export async function setChatroomAgentCanvasAccess(
  chatroomId: string,
  agentId: string,
  granted: boolean,
): Promise<void> {
  await http.patch(`/chatrooms/${chatroomId}/agents/${agentId}/canvas-access`, {
    granted,
  })
}

/** Grant or revoke one bound agent's canvas writing ([R13.56]).
 *
 *  Creator-only server-side. No allowlist. */
export async function setChatroomAgentCanvasWriteAccess(
  chatroomId: string,
  agentId: string,
  granted: boolean,
): Promise<void> {
  await http.patch(`/chatrooms/${chatroomId}/agents/${agentId}/canvas-write-access`, {
    granted,
  })
}

// Human participants (message authors + guests) with their resolved display
// names. Used to label user messages; `display_name` is null when unset, in
// which case the UI falls back to a truncated id. Never includes email.
// `kind` is decided by the server from who the participant is, never from the name.
export type ChatroomMember = ChatroomMemberOut

export async function listChatroomMembers(
  chatroomId: string,
): Promise<ChatroomMember[]> {
  return ChatroomsService.listChatroomMembersApiChatroomsChatroomIdMembersGet({ chatroomId })
}

export async function addChatroomAgent(
  chatroomId: string,
  agentId: string,
  role?: ChatroomAgentRole,
): Promise<void> {
  await ChatroomsService.addChatroomAgentApiChatroomsChatroomIdAgentsPost({
    chatroomId,
    requestBody: { agent_id: agentId, ...(role ? { role } : {}) },
  })
}

export async function setChatroomAgentAppearance(
  chatroomId: string, agentId: string, bubbleColor: AgentBubbleColor | null,
): Promise<void> {
  await ChatroomsService.patchChatroomAgentAppearanceApiChatroomsChatroomIdAgentsAgentIdAppearancePatch({
    chatroomId, agentId, requestBody: { bubble_color: bubbleColor },
  })
}

export async function setChatroomAgentRole(
  chatroomId: string,
  agentId: string,
  role: ChatroomAgentRole,
): Promise<void> {
  await ChatroomsService.patchChatroomAgentRoleApiChatroomsChatroomIdAgentsAgentIdPatch({
    chatroomId,
    agentId,
    requestBody: { role },
  })
}

export async function removeChatroomAgent(
  chatroomId: string,
  agentId: string,
): Promise<void> {
  await ChatroomsService.removeChatroomAgentApiChatroomsChatroomIdAgentsAgentIdDelete({
    chatroomId,
    agentId,
  })
}

// ---- observations (creator-only, R28.03) -----------------------------------

// Bridge B1: ObservationOut.release_target is typed `Record<string, any> | null`
// (the backend response model is still an untyped dict — enum-sweep FU-13). The
// runtime value is the discriminated ReleaseTarget the backend emits, so we
// re-type that one field. Remove this helper when FU-13 gives the field a nested
// model.
//
// `blocks` is the same bridge for the same reason ([R28.15]): the column is JSONB
// and the generated client types it as `Record<string, any>[]`. The re-type is a
// claim about what the server writes, not a guarantee — which is exactly why the
// renderer switches on `kind` exhaustively and falls back for anything else, so a
// row written by a newer release still renders (AC-13).
function toObservation(o: ObservationOut): Observation {
  return {
    ...o,
    release_target: o.release_target as ReleaseTarget | null,
    blocks: (o.blocks ?? []) as ObservationBlock[],
  }
}

export async function listObservations(
  chatroomId: string,
  params: { before?: string; limit?: number } = {},
): Promise<Observation[]> {
  const rows = await ObservationsService.listObservationsApiChatroomsChatroomIdObservationsGet({
    chatroomId,
    ...params,
  })
  return rows.map(toObservation)
}

export type ReleaseBody =
  | { target: 'room'; content_override?: string }
  | { target: 'agents'; agent_ids: string[]; wake: boolean; content_override?: string }

export async function releaseObservation(
  chatroomId: string,
  observationId: string,
  body: ReleaseBody,
): Promise<Observation> {
  const released =
    await ObservationsService.releaseObservationApiChatroomsChatroomIdObservationsObservationIdReleasePost(
      { chatroomId, observationId, requestBody: body },
    )
  return toObservation(released)
}

export async function deleteObservation(
  chatroomId: string,
  observationId: string,
): Promise<void> {
  await ObservationsService.deleteObservationApiChatroomsChatroomIdObservationsObservationIdDelete(
    { chatroomId, observationId },
  )
}

// ---- messages ------------------------------------------------------------

// MessageOut.created_at is `string | null` in the contract (the pydantic model
// declares it Optional), but a persisted message always carries a timestamp;
// the slice's Message keeps the non-null shape its consumers (sorting, display)
// rely on. This bridge re-types that single field. Message is assignable to
// MessageOut, so the assertion is checked, not a blind `unknown` cast.
function toMessage(m: MessageOut): Message {
  return m as Message
}

export async function listMessages(
  chatroomId: string,
  params: { before?: string; since?: string; limit?: number } = {},
): Promise<Message[]> {
  const rows = await MessagesService.listMessagesApiChatroomsChatroomIdMessagesGet({
    chatroomId,
    ...params,
  })
  return rows.map(toMessage)
}

export async function sendMessage(
  chatroomId: string,
  payload: { content_md: string; attachment_ids?: string[]; mention_agent_ids?: string[] },
): Promise<Message> {
  return toMessage(
    await MessagesService.sendMessageApiChatroomsChatroomIdMessagesPost({
      chatroomId,
      requestBody: payload,
    }),
  )
}

export async function getMessage(messageId: string): Promise<Message> {
  return toMessage(await MessagesService.readMessageApiMessagesMessageIdGet({ messageId }))
}

export async function getChatroomPresence(chatroomId: string): Promise<string[]> {
  const presence = await ChatroomsService.getChatroomPresenceApiChatroomsChatroomIdPresenceGet({
    chatroomId,
  })
  return presence.user_ids
}

// F-13: room-scoped approvals read side, so a client can discover a gate
// whose `approval.requested` frame was missed while disconnected.
export async function listChatroomApprovals(chatroomId: string): Promise<ApprovalWithVotes[]> {
  return ChatroomsService.listChatroomApprovalsApiChatroomsChatroomIdApprovalsGet({ chatroomId })
}

export async function editMessage(
  messageId: string,
  version: number,
  content_md: string,
): Promise<Message> {
  return toMessage(
    await MessagesService.editMessageApiMessagesMessageIdPatch({
      messageId,
      ifMatch: String(version),
      requestBody: { content_md },
    }),
  )
}

export async function deleteMessage(messageId: string): Promise<void> {
  await MessagesService.deleteMessageApiMessagesMessageIdDelete({ messageId })
}

// ---- attachments ---------------------------------------------------------

export async function uploadSingleShot(
  chatroomId: string,
  file: File,
): Promise<Attachment> {
  return AttachmentsService.createSingleShotApiChatroomsChatroomIdAttachmentsPost({
    chatroomId,
    formData: {
      file: asBinaryFormField(file),
      mime: file.type || 'application/octet-stream',
    },
  })
}

export async function getAttachment(
  attachmentId: string,
): Promise<AttachmentDownload> {
  return AttachmentsService.readAttachmentApiAttachmentsAttachmentIdGet({ attachmentId })
}

// ---- search + export -----------------------------------------------------

export async function searchMessages(
  chatroomId: string,
  q: string,
  limit = 50,
): Promise<SearchResponse> {
  return SearchService.searchMessagesApiChatroomsChatroomIdSearchGet({ chatroomId, q, limit })
}

export interface ExportOptions {
  format?: 'markdown' | 'json' | 'pdf'
  date_range?: 'all' | 'last_7_days' | 'last_30_days' | 'custom'
  start?: string
  end?: string
  /** A ZIP with an `attachments/` folder; the server defaults to true. */
  include_attachments?: boolean
}

export async function createExport(
  chatroomId: string,
  opts: ExportOptions = {},
): Promise<{ job_id: string; status: string }> {
  return ExportsService.createExportApiChatroomsChatroomIdExportPost({
    chatroomId,
    requestBody: opts,
  })
}

export async function getExport(jobId: string): Promise<ExportStatus> {
  return ExportsService.getExportApiExportsJobIdGet({ jobId })
}

// ---- guests --------------------------------------------------------------

export async function enrollGuest(
  chatroomId: string,
  guestToken: string,
  displayName?: string,
): Promise<void> {
  await GuestsService.enrollGuestApiGuestChatroomIdGuestTokenEnrollPost({
    chatroomId,
    guestToken,
    ...(displayName ? { requestBody: { display_name: displayName } } : {}),
  })
}

export interface GuestSessionResult {
  access_token: string
  guest_session_id: string
  display_name: string
  is_resuming: boolean
}

export async function createGuestSession(
  chatroomId: string,
  guestToken: string,
  displayName: string,
  browserId?: string,
): Promise<GuestSessionResult> {
  const res = await http.post<GuestSessionResult>(
    `/guest/${encodeURIComponent(chatroomId)}/${encodeURIComponent(guestToken)}/session`,
    { display_name: displayName, ...(browserId ? { browser_id: browserId } : {}) },
  )
  return res.data
}

/** Returns the name as stored (normalised), which is what other viewers see. */
export async function updateGuestDisplayName(
  guestSessionId: string,
  displayName: string,
): Promise<GuestDisplayNameOut> {
  const res = await http.put<GuestDisplayNameOut>(
    `/guest/session/${encodeURIComponent(guestSessionId)}/display-name`,
    { display_name: displayName },
  )
  return res.data
}

// ---- /compact slash command (G.10) ---------------------------------------

export async function compactChatroom(
  chatroomId: string,
): Promise<void> {
  // The endpoint returns a 202 body (Record<string, string>); the caller only
  // awaits completion, so the wrapper stays Promise<void>.
  await ChatroomsService.compactChatroomApiChatroomsChatroomIdCompactPost({ chatroomId })
}

// ---- room wake-up settings ([R15.25]) --------------------------------------

export type RoomWakeup = RoomWakeupOut
export type RoomWakeupPatch = Omit<RoomWakeupPatchIn, 'binding_id' | 'expected_version'>

/** One bound agent's wake-up settings in this room: effective values, where each
 *  came from, and the binding version a write must name. */
export async function getRoomWakeup(chatroomId: string, agentId: string): Promise<RoomWakeup> {
  return ChatroomsService.getRoomWakeupApiChatroomsChatroomIdAgentsAgentIdWakeupGet({ chatroomId, agentId })
}

/** Change room overrides only; the shared agent is never written. A stale
 *  `expected_version` or a rebound agent is a 409. */
export async function patchRoomWakeup(
  chatroomId: string,
  agentId: string,
  current: Pick<RoomWakeup, 'binding_id' | 'version'>,
  patch: RoomWakeupPatch,
): Promise<RoomWakeup> {
  return ChatroomsService.patchRoomWakeupApiChatroomsChatroomIdAgentsAgentIdWakeupPatch({
    chatroomId,
    agentId,
    requestBody: { ...patch, binding_id: current.binding_id, expected_version: current.version },
  })
}

// ---- class start and per-type time limits (room creator only) -------------

export type ClassStart = ClassStartOut
export type ClassStartPatch = ClassStartPatchIn
export type ActivityTimeLimit = ActivityTimeLimitItem

export async function getClassStart(chatroomId: string): Promise<ClassStart> {
  return ChatroomsService.getClassStartApiChatroomsChatroomIdClassStartGet({ chatroomId })
}

/** Omitted fields keep the stored value; the first write must carry all three
 *  settings. `reset: true` clears the start so the room can run another class. */
export async function patchClassStart(
  chatroomId: string,
  patch: ClassStartPatch,
): Promise<ClassStart> {
  return ChatroomsService.patchClassStartApiChatroomsChatroomIdClassStartPatch({
    chatroomId,
    requestBody: patch,
  })
}

/** Stops every automatic agent wake-up in the room until it is reopened. Idempotent,
 *  and works whether or not class start is configured. */
export async function closeClass(chatroomId: string): Promise<ClassStart> {
  return ChatroomsService.closeClassApiChatroomsChatroomIdClassClosePost({ chatroomId })
}

export async function reopenClass(chatroomId: string): Promise<ClassStart> {
  return ChatroomsService.reopenClassApiChatroomsChatroomIdClassCloseDelete({ chatroomId })
}

/** The room's overrides. A null limit is an explicit "no limit"; a type absent
 *  from the list uses its own default. */
export async function getActivityTimeLimits(chatroomId: string): Promise<ActivityTimeLimit[]> {
  const res = await ChatroomsService.getActivityTimeLimitsApiChatroomsChatroomIdActivityTimeLimitsGet({
    chatroomId,
  })
  return res.limits
}

/** Replaces the whole override set. */
export async function putActivityTimeLimits(
  chatroomId: string,
  limits: ActivityTimeLimit[],
): Promise<ActivityTimeLimit[]> {
  const res = await ChatroomsService.putActivityTimeLimitsApiChatroomsChatroomIdActivityTimeLimitsPut({
    chatroomId,
    requestBody: { limits },
  })
  return res.limits
}

export async function resetRoomWakeup(
  chatroomId: string,
  agentId: string,
  current: Pick<RoomWakeup, 'binding_id' | 'version'>,
  scope: RoomWakeupResetIn['scope'],
): Promise<RoomWakeup> {
  return ChatroomsService.resetRoomWakeupApiChatroomsChatroomIdAgentsAgentIdWakeupResetPost({
    chatroomId,
    agentId,
    requestBody: { binding_id: current.binding_id, expected_version: current.version, scope },
  })
}
