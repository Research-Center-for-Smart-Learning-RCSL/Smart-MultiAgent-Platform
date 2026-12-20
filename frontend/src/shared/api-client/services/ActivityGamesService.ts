/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { DrawIn } from '../models/DrawIn';
import type { GamePlayOutcomeOut } from '../models/GamePlayOutcomeOut';
import type { GameStateOut } from '../models/GameStateOut';
import type { PlayIn } from '../models/PlayIn';
import type { StagingIn } from '../models/StagingIn';
import type { CancelablePromise } from '../core/CancelablePromise';
import { OpenAPI } from '../core/OpenAPI';
import { request as __request } from '../core/request';
export class ActivityGamesService {
    /**
     * Get Activity Game
     * The room's game, with the caller's own rack and nobody else's.
     *
     * Reading can persist turns that expired, so this commits, and tells the room when
     * it did: every other client still holds the old version.
     * @returns GameStateOut Successful Response
     * @throws ApiError
     */
    public static getActivityGameApiChatroomsChatroomIdActivityGameGet({
        chatroomId,
    }: {
        chatroomId: string,
    }): CancelablePromise<GameStateOut> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/api/chatrooms/{chatroom_id}/activity-game',
            path: {
                'chatroom_id': chatroomId,
            },
            errors: {
                422: `Request Validation Problem`,
            },
        });
    }
    /**
     * Draw Activity Game
     * Take the top tile of the pile and end the turn; on an empty pile, pass.
     * @returns GameStateOut Successful Response
     * @throws ApiError
     */
    public static drawActivityGameApiChatroomsChatroomIdActivityGameDrawsPost({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: DrawIn,
    }): CancelablePromise<GameStateOut> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/activity-game/draws',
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
     * Play Activity Game
     * Propose the next table, accepted or refused whole.
     *
     * A proposal that breaks a rule of the game (a set that forms nothing, of the wrong
     * size, or too many sets taken apart) is recorded and ends the turn with a penalty
     * draw, so it is answered 200 with the rule broken and the new state. A malformed
     * or stale request costs nothing and keeps its error status.
     * @returns GamePlayOutcomeOut Successful Response
     * @throws ApiError
     */
    public static playActivityGameApiChatroomsChatroomIdActivityGamePlaysPost({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: PlayIn,
    }): CancelablePromise<GamePlayOutcomeOut> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/api/chatrooms/{chatroom_id}/activity-game/plays',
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
     * Put Activity Game Staging
     * Show the room the arrangement the caller is building on their turn ([R30.56]).
     * @returns void
     * @throws ApiError
     */
    public static putActivityGameStagingApiChatroomsChatroomIdActivityGameStagingPut({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: StagingIn,
    }): CancelablePromise<void> {
        return __request(OpenAPI, {
            method: 'PUT',
            url: '/api/chatrooms/{chatroom_id}/activity-game/staging',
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
}
