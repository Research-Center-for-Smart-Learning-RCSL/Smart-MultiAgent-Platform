/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { ChatroomAgentBubbleColor } from './ChatroomAgentBubbleColor';
export type AgentRef = {
    activity_type_allowlist?: (Array<string> | null);
    agent_id: string;
    bubble_color?: (ChatroomAgentBubbleColor | null);
    classroom_role?: ('none' | 'teacher' | 'peer' | 'analyst' | null);
    may_control_activities?: (boolean | null);
    may_read_canvas?: (boolean | null);
    may_read_drafts?: (boolean | null);
    may_write_canvas?: (boolean | null);
    name?: (string | null);
    plays_games?: (boolean | null);
    role?: ('normal' | 'observer' | null);
};

