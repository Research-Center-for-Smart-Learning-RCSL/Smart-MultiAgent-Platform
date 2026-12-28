/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { ActivityTimeLimitsBody } from '../models/ActivityTimeLimitsBody';
import type { AgentActivityControlIn } from '../models/AgentActivityControlIn';
import type { AgentAppearanceIn } from '../models/AgentAppearanceIn';
import type { AgentCanvasAccessIn } from '../models/AgentCanvasAccessIn';
import type { AgentCanvasWriteAccessIn } from '../models/AgentCanvasWriteAccessIn';
import type { AgentClassroomRoleIn } from '../models/AgentClassroomRoleIn';
import type { AgentDraftAccessIn } from '../models/AgentDraftAccessIn';
import type { AgentGameSeatIn } from '../models/AgentGameSeatIn';
import type { AgentLabelOut } from '../models/AgentLabelOut';
import type { AgentRef } from '../models/AgentRef';
import type { AgentRolePatchIn } from '../models/AgentRolePatchIn';
import type { ApprovalWithVotesOut } from '../models/ApprovalWithVotesOut';
import type { ChatroomCreateIn } from '../models/ChatroomCreateIn';
import type { ChatroomMemberGroupsIn } from '../models/ChatroomMemberGroupsIn';
import type { ChatroomMemberGroupsOut } from '../models/ChatroomMemberGroupsOut';
import type { ChatroomMemberOut } from '../models/ChatroomMemberOut';
import type { ChatroomOut } from '../models/ChatroomOut';
import type { ChatroomPatchIn } from '../models/ChatroomPatchIn';
import type { ClassStartOut } from '../models/ClassStartOut';
import type { ClassStartPatchIn } from '../models/ClassStartPatchIn';
import type { GuestBanOut } from '../models/GuestBanOut';
import type { GuestLinkOut } from '../models/GuestLinkOut';
import type { GuestRemoveIn } from '../models/GuestRemoveIn';
import type { PresenceOut } from '../models/PresenceOut';
import type { RoomWakeupOut } from '../models/RoomWakeupOut';
import type { RoomWakeupPatchIn } from '../models/RoomWakeupPatchIn';
import type { RoomWakeupResetIn } from '../models/RoomWakeupResetIn';
import type { CancelablePromise } from '../core/CancelablePromise';
import { OpenAPI } from '../core/OpenAPI';
import { request as __request } from '../core/request';
export class ChatroomsService {
    /**
     * Delete Chatroom
     * @returns void
     * @throws ApiError
     */
    public static deleteChatroomApiChatroomsChatroomIdDelete({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'DELETE',
            url: '/api/chatrooms/{chatroom_id}',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Read Chatroom
     * @returns ChatroomOut Successful Response
     * @throws ApiError
     */
    public static readChatroomApiChatroomsChatroomIdGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<ChatroomOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom
     * @returns ChatroomOut Successful Response
     * @throws ApiError
     */
    public static patchChatroomApiChatroomsChatroomIdPatch({
        chatroomId,
        ifMatch,
        requestBody,
    }: {
        chatroomId: string,
        ifMatch: string,
        requestBody: ChatroomPatchIn,
    }): CancelablePromise<ChatroomOut> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}',
            path: {
                'chatroom_id': chatroomId,
            },
            headers: {
                'If-Match': ifMatch,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Get Activity Time Limits
     * @returns ActivityTimeLimitsBody Successful Response
     * @throws ApiError
     */
    public static getActivityTimeLimitsApiChatroomsChatroomIdActivityTimeLimitsGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<ActivityTimeLimitsBody> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/activity-time-limits',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Put Activity Time Limits
     * Replace the overrides. A type left out falls back to its default.
     *
     * Every type id is resolved for the room's own project first, as the grant
     * route does, so another tenant's type id is a 422 and never a stored row.
     * @returns ActivityTimeLimitsBody Successful Response
     * @throws ApiError
     */
    public static putActivityTimeLimitsApiChatroomsChatroomIdActivityTimeLimitsPut({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: ActivityTimeLimitsBody,
    }): CancelablePromise<ActivityTimeLimitsBody> {
        return __request(OpenAPI, {
            method: 'PUT',
            url: '/api/chatrooms/{chatroom_id}/activity-time-limits',
            path: {
                'chatroom_id': chatroomId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List Chatroom Agent Labels
     * Names for the agents the room's history shows, bound or not, deleted or not.
     *
     * The bound list cannot serve history: it drops unbound agents, and observer
     * bindings for anyone but the creator. This read names only ids already present
     * in the room's live messages (authors, and the observer a release disclosed),
     * so it neither enumerates the project's agents nor reveals an observer binding
     * ([R28.10]). Gated like the messages it labels ([R13.32]). Ids with no stored
     * name are omitted; the client labels them as an unknown agent.
     * @returns AgentLabelOut Successful Response
     * @throws ApiError
     */
    public static listChatroomAgentLabelsApiChatroomsChatroomIdAgentLabelsGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<Array<AgentLabelOut>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/agent-labels',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List Chatroom Agents
     * @returns AgentRef Successful Response
     * @throws ApiError
     */
    public static listChatroomAgentsApiChatroomsChatroomIdAgentsGet({
        chatroomId,
        limit = 100,
        offset,
    }: {
        chatroomId: string,
        /**
         * Max items to return
         */
        limit?: number,
        /**
         * Number of items to skip
         */
        offset?: number,
    }): CancelablePromise<Array<AgentRef>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/agents',
            path: {
                'chatroom_id': chatroomId,
            },
            query: {
                'limit': limit,
                'offset': offset,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Add Chatroom Agent
     * @returns void
     * @throws ApiError
     */
    public static addChatroomAgentApiChatroomsChatroomIdAgentsPost({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: AgentRef,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/agents',
            path: {
                'chatroom_id': chatroomId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Remove Chatroom Agent
     * @returns void
     * @throws ApiError
     */
    public static removeChatroomAgentApiChatroomsChatroomIdAgentsAgentIdDelete({
        chatroomId,
        agentId,
    }: {
        chatroomId: string,
        agentId: string,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'DELETE',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Role
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentRoleApiChatroomsChatroomIdAgentsAgentIdPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentRolePatchIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Activity Control
     * Delegate activity start/end authority in this room to a bound agent ([R30.37]).
     *
     * ``ensure_room_creator``, matching every other authority decision about this
     * room's bindings — and matching the gate on starting a round itself, which is
     * the authority being handed out. Nobody who cannot start an activity may grant
     * the power to.
     *
     * Every type id is resolved for the room's own project before anything is
     * written. That check has to live here: the conversation context stores the
     * allowlist but cannot see an activity type ([R30.05]), so the route is the only
     * layer that can perform it — the same shape as ``_assert_mcp_binding_in_project``
     * in ``activities.py``. Resolving before writing is what keeps a cross-project or
     * deleted id a 422 rather than a stored id that quietly resolves to nothing later.
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentActivityControlApiChatroomsChatroomIdAgentsAgentIdActivityControlPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentActivityControlIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/activity-control',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Appearance
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentAppearanceApiChatroomsChatroomIdAgentsAgentIdAppearancePatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentAppearanceIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/appearance',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Canvas Access
     * Let one bound agent read this room's canvas content ([R13.47]).
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentCanvasAccessApiChatroomsChatroomIdAgentsAgentIdCanvasAccessPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentCanvasAccessIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/canvas-access',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Canvas Write Access
     * Let one bound agent write to this room's canvas ([R13.56]).
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentCanvasWriteAccessApiChatroomsChatroomIdAgentsAgentIdCanvasWriteAccessPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentCanvasWriteAccessIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/canvas-write-access',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Classroom Role
     * Set a binding's classroom role ([R34.01]).
     *
     * Creator-gated like every other authority decision about this room's bindings:
     * the role decides whose replies are held for review and who may notify whom.
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentClassroomRoleApiChatroomsChatroomIdAgentsAgentIdClassroomRolePatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentClassroomRoleIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/classroom-role',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Draft Access
     * Let one bound agent read this room's unsent text ([R32.03]).
     *
     * ``ensure_room_creator``, matching every other authority decision about this
     * room's bindings. It is the strictest gate available and this is the surface that
     * most deserves it: what is being handed out is the ability to read text the people
     * in this room have not chosen to send.
     *
     * **Its own route rather than a field on the role patch**, for the reason
     * ``activity-control`` is: a different authority with a different meaning, so the
     * audit trail carries one action per decision and a role change cannot silently
     * carry a grant along with it.
     *
     * Unlike ``activity-control`` there is nothing to validate before writing — no
     * allowlist, no cross-context resolution — because the read-time gates in
     * ``draft_tools`` are what bound this authority ([R32.04]). A grant is therefore
     * exactly as narrow as the room's own activity types already are.
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentDraftAccessApiChatroomsChatroomIdAgentsAgentIdDraftAccessPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentDraftAccessIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/draft-access',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Chatroom Agent Game Seat
     * Seat a bound agent in this room's game rounds ([R30.58]).
     *
     * Creator-gated like every other decision about this room's bindings. Its own
     * route, like ``draft-access``, so the audit trail carries one action per
     * decision. A round already running keeps its roster.
     * @returns void
     * @throws ApiError
     */
    public static patchChatroomAgentGameSeatApiChatroomsChatroomIdAgentsAgentIdGameSeatPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: AgentGameSeatIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/game-seat',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Get Room Wakeup
     * @returns RoomWakeupOut Successful Response
     * @throws ApiError
     */
    public static getRoomWakeupApiChatroomsChatroomIdAgentsAgentIdWakeupGet({
        chatroomId,
        agentId,
    }: {
        chatroomId: string,
        agentId: string,
    }): CancelablePromise<RoomWakeupOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/wakeup',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Room Wakeup
     * Supplied fields replace the room's value and drop the agent's adjustment of
     * the same field; nothing is written to the shared agent.
     * @returns RoomWakeupOut Successful Response
     * @throws ApiError
     */
    public static patchRoomWakeupApiChatroomsChatroomIdAgentsAgentIdWakeupPatch({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: RoomWakeupPatchIn,
    }): CancelablePromise<RoomWakeupOut> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/wakeup',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Reset Room Wakeup
     * ``runtime`` drops the agent's own adjustments; ``room`` also returns every
     * room value to the designer's current defaults. Neither touches other rooms.
     * @returns RoomWakeupOut Successful Response
     * @throws ApiError
     */
    public static resetRoomWakeupApiChatroomsChatroomIdAgentsAgentIdWakeupResetPost({
        chatroomId,
        agentId,
        requestBody,
    }: {
        chatroomId: string,
        agentId: string,
        requestBody: RoomWakeupResetIn,
    }): CancelablePromise<RoomWakeupOut> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/agents/{agent_id}/wakeup/reset',
            path: {
                'chatroom_id': chatroomId,
                'agent_id': agentId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List approval gates raised in a chatroom
     * Room-scoped read side for F-13: the connect-time client reconcile fetches
     * this list to discover an approval gate whose `approval.requested` WS frame
     * was missed while disconnected. Gated the same way as every other room read
     * (`resolve_room_access` + `ensure_can_read`), not by project membership --
     * the room is the resource here, and a platform admin passes `ensure_can_read`
     * the same way every other room read already does. Rows created before the
     * `chatroom_id` column existed are simply absent, not an error (Q-4 of the
     * task dossier: no backfill).
     * @returns ApprovalWithVotesOut Successful Response
     * @throws ApiError
     */
    public static listChatroomApprovalsApiChatroomsChatroomIdApprovalsGet({
        chatroomId,
        limit = 100,
        offset,
    }: {
        chatroomId: string,
        /**
         * Max items to return
         */
        limit?: number,
        /**
         * Number of items to skip
         */
        offset?: number,
    }): CancelablePromise<Array<ApprovalWithVotesOut>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/approvals',
            path: {
                'chatroom_id': chatroomId,
            },
            query: {
                'limit': limit,
                'offset': offset,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Reopen Class
     * Reopen a closed class ([R15.30]); idempotent. The class-start record is otherwise kept.
     * @returns ClassStartOut Successful Response
     * @throws ApiError
     */
    public static reopenClassApiChatroomsChatroomIdClassCloseDelete({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<ClassStartOut> {
        return __request(OpenAPI, {
            method: 'DELETE',
            url: '/api/chatrooms/{chatroom_id}/class-close',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Close Class
     * Close the class by hand ([R15.30]); idempotent, with or without a class-start setting.
     * @returns ClassStartOut Successful Response
     * @throws ApiError
     */
    public static closeClassApiChatroomsChatroomIdClassClosePost({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<ClassStartOut> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/class-close',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Get Class Start
     * @returns ClassStartOut Successful Response
     * @throws ApiError
     */
    public static getClassStartApiChatroomsChatroomIdClassStartGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<ClassStartOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/class-start',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Patch Class Start
     * @returns ClassStartOut Successful Response
     * @throws ApiError
     */
    public static patchClassStartApiChatroomsChatroomIdClassStartPatch({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: ClassStartPatchIn,
    }): CancelablePromise<ClassStartOut> {
        return __request(OpenAPI, {
            method: 'PATCH',
            url: '/api/chatrooms/{chatroom_id}/class-start',
            path: {
                'chatroom_id': chatroomId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Force context compaction for active agents in this room (G.10)
     * Trigger an immediate compaction pass for the room.
     *
     * Records a one-shot intent flag (K.2): the next agent turn in this room
     * reads + clears it and forces a compaction pass before its provider call
     * (``turn_engine._consume_compact_flag``). Returns 202 so the frontend slash
     * command completes immediately.
     * @returns string Successful Response
     * @throws ApiError
     */
    public static compactChatroomApiChatroomsChatroomIdCompactPost({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<Record<string, string>> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/compact',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List Guest Bans
     * @returns GuestBanOut Successful Response
     * @throws ApiError
     */
    public static listGuestBansApiChatroomsChatroomIdGuestBansGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<Array<GuestBanOut>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/guest-bans',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Unban Guest
     * @returns void
     * @throws ApiError
     */
    public static unbanGuestApiChatroomsChatroomIdGuestBansBanIdDelete({
        chatroomId,
        banId,
    }: {
        chatroomId: string,
        banId: string,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'DELETE',
            url: '/api/chatrooms/{chatroom_id}/guest-bans/{ban_id}',
            path: {
                'chatroom_id': chatroomId,
                'ban_id': banId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Read Guest Link
     * @returns GuestLinkOut Successful Response
     * @throws ApiError
     */
    public static readGuestLinkApiChatroomsChatroomIdGuestLinkGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<GuestLinkOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/guest-link',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Rotate Guest Link
     * @returns GuestLinkOut Successful Response
     * @throws ApiError
     */
    public static rotateGuestLinkApiChatroomsChatroomIdGuestLinkRotatePost({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<GuestLinkOut> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/guest-link/rotate',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Remove Guest
     * @returns void
     * @throws ApiError
     */
    public static removeGuestApiChatroomsChatroomIdGuestsGuestSessionIdRemovePost({
        chatroomId,
        guestSessionId,
        requestBody,
    }: {
        chatroomId: string,
        guestSessionId: string,
        requestBody: GuestRemoveIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/guests/{guest_session_id}/remove',
            path: {
                'chatroom_id': chatroomId,
                'guest_session_id': guestSessionId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List Chatroom Member Groups
     * This room's live Member Group bindings (R13.29).
     *
     * A binding whose group was since deleted is omitted. The stored row is left
     * alone — the ACL already ignores it, and the repository deliberately does not
     * read tenancy's `deleted_at` — but it must not be *reported*, because the
     * settings UI sends this list straight back on the next edit and the PUT
     * refuses a deleted id. Reading raw rows here wedged the picker permanently.
     * @returns ChatroomMemberGroupsOut Successful Response
     * @throws ApiError
     */
    public static listChatroomMemberGroupsApiChatroomsChatroomIdMemberGroupsGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<ChatroomMemberGroupsOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/member-groups',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Set Chatroom Member Groups
     * Replace this room's Member Group bindings (R13.29).
     *
     * SEC: every id is checked to belong to **this room's** project before it is
     * written. Without that, an owner of project A could bind a group from project B
     * to a room in A and hand B's members a room they have no standing in — a
     * cross-project grant assembled entirely out of ids the caller is allowed to
     * know. The check reads the group rows rather than trusting the request.
     * @returns ChatroomMemberGroupsOut Successful Response
     * @throws ApiError
     */
    public static setChatroomMemberGroupsApiChatroomsChatroomIdMemberGroupsPut({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: ChatroomMemberGroupsIn,
    }): CancelablePromise<ChatroomMemberGroupsOut> {
        return __request(OpenAPI, {
            method: 'PUT',
            url: '/api/chatrooms/{chatroom_id}/member-groups',
            path: {
                'chatroom_id': chatroomId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List Chatroom Members
     * Resolve human participants to display names so the client can label
     * message authors (REST history + live WS messages share one map).
     *
     * Only ``user_id``, ``display_name`` and ``kind`` are returned — never email — so a room
     * member (including a guest) cannot harvest other participants' login
     * identifiers. The id set is the union of distinct human message authors,
     * enrolled registered guests, everyone currently present, and the room's
     * anonymous guest sessions; a registered guest's per-room display name takes
     * precedence over their account display name. Present users are named because a
     * reader who never posts is otherwise shown as an id in the participant list and
     * typing indicator; presence holds only principals that passed this same gate.
     * Names left unset resolve to ``null`` and the client falls back to a short id.
     * Gated like the messages it labels ([R13.32]).
     *
     * ``kind`` marks guest identities ([R13.33]): every anonymous session, and a
     * registered guest holding no role in the room's project.
     * @returns ChatroomMemberOut Successful Response
     * @throws ApiError
     */
    public static listChatroomMembersApiChatroomsChatroomIdMembersGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<Array<ChatroomMemberOut>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/members',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Snapshot of users currently present via WebSocket
     * @returns PresenceOut Successful Response
     * @throws ApiError
     */
    public static getChatroomPresenceApiChatroomsChatroomIdPresenceGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<PresenceOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/presence',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * List Chatrooms
     * @returns ChatroomOut Successful Response
     * @throws ApiError
     */
    public static listChatroomsApiWorkspacesWorkspaceIdChatroomsGet({
        workspaceId,
        limit = 100,
        offset,
    }: {
        workspaceId: string,
        /**
         * Max items to return
         */
        limit?: number,
        /**
         * Number of items to skip
         */
        offset?: number,
    }): CancelablePromise<Array<ChatroomOut>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/workspaces/{workspace_id}/chatrooms',
            path: {
                'workspace_id': workspaceId,
            },
            query: {
                'limit': limit,
                'offset': offset,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Create Chatroom
     * @returns ChatroomOut Successful Response
     * @throws ApiError
     */
    public static createChatroomApiWorkspacesWorkspaceIdChatroomsPost({
        workspaceId,
        requestBody,
    }: {
        workspaceId: string,
        requestBody: ChatroomCreateIn,
    }): CancelablePromise<ChatroomOut> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/workspaces/{workspace_id}/chatrooms',
            path: {
                'workspace_id': workspaceId,
            },
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
}
