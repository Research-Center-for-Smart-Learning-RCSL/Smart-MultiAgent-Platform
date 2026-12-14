/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { ValidatorKind } from './ValidatorKind';
/**
 * Full editable representation for an edit; ``key`` is intentionally absent
 * (never editable, R30.23). The edit form pre-fills and resubmits every field,
 * so the service diffs this against the stored row to decide the version bump.
 */
export type ActivityTypeUpdateIn = {
    creativity_scoring?: (Record<string, any> | null);
    default_time_limit_minutes?: (number | null);
    echo_includes_content?: boolean;
    expose_payload_to_agent?: boolean;
    game_config?: (Record<string, any> | null);
    group_config?: (Record<string, any> | null);
    name: string;
    payload_schema: Record<string, any>;
    retention_days?: (number | null);
    validator_config?: Record<string, any>;
    validator_kind: ValidatorKind;
};

