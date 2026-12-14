/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { DrawIn } from '../models/DrawIn';
import type { GameStateOut } from '../models/GameStateOut';
import type { PlayIn } from '../models/PlayIn';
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
     * Propose the next table. Accepted whole or refused whole, with the rule broken.
     * @returns GameStateOut Successful Response
     * @throws ApiError
     */
    public static playActivityGameApiChatroomsChatroomIdActivityGamePlaysPost({
        chatroomId,
        requestBody,
    }: {
        chatroomId: string,
        requestBody: PlayIn,
    }): CancelablePromise<GameStateOut> {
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
}
