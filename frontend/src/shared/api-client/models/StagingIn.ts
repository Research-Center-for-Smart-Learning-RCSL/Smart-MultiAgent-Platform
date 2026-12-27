/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
/**
 * What the caller is arranging: sets in progress and table tiles not yet placed.
 */
export type StagingIn = {
    base_version: number;
    loose: Array<number>;
    sets: Array<Array<number>>;
    structures?: Array<('lr' | 'tb' | null)>;
};

