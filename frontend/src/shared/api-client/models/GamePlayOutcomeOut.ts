/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { GameRejectionOut } from './GameRejectionOut';
import type { GameStateOut } from './GameStateOut';
export type GamePlayOutcomeOut = {
    accepted: boolean;
    rejection: (GameRejectionOut | null);
    state: GameStateOut;
};

