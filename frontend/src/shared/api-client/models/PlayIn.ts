/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
/**
 * The whole next table, as sets of tile ids, and the version it was built on.
 */
export type PlayIn = {
    base_version: number;
    structures?: Array<('lr' | 'tb' | null)>;
    table: Array<Array<number>>;
};

