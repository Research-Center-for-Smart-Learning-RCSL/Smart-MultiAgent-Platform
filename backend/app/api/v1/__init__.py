"""v1 API router registry.

Collects all routers into a single list so the application factory can
mount them with a loop instead of 49 individual ``include_router`` calls.
Conditional routers (e.g. metrics) are handled by the ``conditional``
flag -- the factory checks it at mount time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fastapi import APIRouter

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True, slots=True)
class RouterEntry:
    """A router plus an optional guard that decides whether to mount it."""

    router: APIRouter
    # When set, the router is only mounted if the callable returns True.
    condition: Callable[[], bool] | None = None


def _build_registry() -> list[RouterEntry]:
    """Build the full list of v1 routers.

    Imports are done inside this function to avoid circular import issues
    at module load time and to keep the registry self-contained.
    """
    from app.api.v1 import (
        activities as activity_routes,
    )
    from app.api.v1 import (
        activity_games as activity_game_routes,
    )
    from app.api.v1 import (
        admin as admin_routes,
    )
    from app.api.v1 import (
        admin_ip_bans as admin_ip_ban_routes,
    )
    from app.api.v1 import (
        agent_groups as agent_group_routes,
    )
    from app.api.v1 import (
        agent_workspace as agent_workspace_routes,
    )
    from app.api.v1 import (
        agents as agent_routes,
    )
    from app.api.v1 import (
        attachments as attachment_routes,
    )
    from app.api.v1 import (
        auth as auth_routes,
    )
    from app.api.v1 import (
        canvas as canvas_routes,
    )
    from app.api.v1 import (
        canvas_templates as canvas_template_routes,
    )
    from app.api.v1 import (
        chatrooms as chatroom_routes,
    )
    from app.api.v1 import (
        class_flow as class_flow_routes,
    )
    from app.api.v1 import (
        classroom_design as classroom_design_routes,
    )
    from app.api.v1 import (
        csp_report as csp_routes,
    )
    from app.api.v1 import (
        dashboard as dashboard_routes,
    )
    from app.api.v1 import (
        exports as export_routes,
    )
    from app.api.v1 import (
        files as file_routes,
    )
    from app.api.v1 import (
        graphrag as graphrag_routes,
    )
    from app.api.v1 import (
        guests as guest_routes,
    )
    from app.api.v1 import (
        healthz,
        metrics,
        readyz,
    )
    from app.api.v1 import (
        invites as invite_routes,
    )
    from app.api.v1 import (
        key_groups as key_group_routes,
    )
    from app.api.v1 import (
        keys as key_routes,
    )
    from app.api.v1 import (
        knowmap as knowmap_routes,
    )
    from app.api.v1 import (
        mcp as mcp_routes,
    )
    from app.api.v1 import (
        member_groups as member_group_routes,
    )
    from app.api.v1 import (
        messages as message_routes,
    )
    from app.api.v1 import (
        model_catalog as model_catalog_routes,
    )
    from app.api.v1 import (
        notifications as notification_routes,
    )
    from app.api.v1 import (
        observations as observation_routes,
    )
    from app.api.v1 import (
        orchestration as orchestration_routes,
    )
    from app.api.v1 import (
        orgs as org_routes,
    )
    from app.api.v1 import (
        project_keys as project_key_routes,
    )
    from app.api.v1 import (
        projects as project_routes,
    )
    from app.api.v1 import (
        prompt_studio as prompt_studio_routes,
    )
    from app.api.v1 import (
        rag as rag_routes,
    )
    from app.api.v1 import (
        research_export as research_export_routes,
    )
    from app.api.v1 import (
        room_wakeup as room_wakeup_routes,
    )
    from app.api.v1 import (
        search as search_routes,
    )
    from app.api.v1 import (
        search_keys as search_key_routes,
    )
    from app.api.v1 import (
        skills as skills_routes,
    )
    from app.api.v1 import (
        tus as tus_routes,
    )
    from app.api.v1 import (
        workflows as workflow_routes,
    )
    from app.api.v1 import (
        workspaces as workspace_routes,
    )
    from app.api.ws import (
        admin_tail as ws_admin_tail,
    )
    from app.api.ws import (
        canvas as ws_canvas,
    )
    from app.api.ws import (
        chatroom as ws_chatroom,
    )
    from app.api.ws import (
        graphrag as ws_graphrag,
    )
    from app.api.ws import (
        knowmap as ws_knowmap,
    )
    from app.api.ws import (
        project as ws_project,
    )
    from app.api.ws import (
        prompt_assistant as ws_prompt_assistant,
    )
    from app.api.ws import (
        rag_configs as ws_rag_configs,
    )
    from app.api.ws import (
        user as ws_user,
    )
    from app.api.ws import (
        workflow_runs as ws_workflow_runs,
    )
    from app.config.settings import get_settings

    def _metrics_enabled() -> bool:
        return get_settings().observability.metrics_enabled

    return [
        # Infrastructure
        RouterEntry(healthz.router),
        RouterEntry(readyz.router),
        RouterEntry(metrics.router, condition=_metrics_enabled),
        # Browser file delivery ([R19a.14])
        RouterEntry(file_routes.router),
        # Auth
        RouterEntry(auth_routes.router),
        # Tenancy
        RouterEntry(org_routes.router),
        RouterEntry(project_routes.router),
        RouterEntry(invite_routes.router),
        # Admin
        RouterEntry(admin_routes.router),
        RouterEntry(admin_ip_ban_routes.router),
        RouterEntry(csp_routes.router),
        # Keys
        RouterEntry(key_routes.router),
        RouterEntry(project_key_routes.router),
        RouterEntry(key_group_routes.project_router),
        RouterEntry(key_group_routes.group_router),
        RouterEntry(search_key_routes.router),
        # Agents
        RouterEntry(agent_routes.project_router),
        RouterEntry(agent_routes.agent_router),
        RouterEntry(agent_group_routes.project_router),
        RouterEntry(agent_group_routes.group_router),
        RouterEntry(agent_workspace_routes.router),
        # Classroom design runs ([R34.08])
        RouterEntry(classroom_design_routes.router),
        # Teacher dashboard ([R33.01]-[R33.02])
        RouterEntry(dashboard_routes.router),
        # Structured activities (project-scoped types + room-scoped sessions/submissions)
        RouterEntry(activity_routes.project_router),
        RouterEntry(activity_routes.chatroom_router),
        RouterEntry(activity_routes.validator_router),
        # Chinese Rummy ([R30.50]-[R30.55]): the room's game, plays and draws
        RouterEntry(activity_game_routes.router),
        # Model catalog (provider/model presets for the config UI)
        RouterEntry(model_catalog_routes.router),
        # RAG
        RouterEntry(rag_routes.project_router),
        RouterEntry(rag_routes.config_router),
        RouterEntry(rag_routes.document_router),
        # GraphRAG
        RouterEntry(graphrag_routes.project_router),
        RouterEntry(graphrag_routes.config_router),
        RouterEntry(graphrag_routes.agent_router),
        RouterEntry(graphrag_routes.admin_router),
        # Knowledge Map (Axis-1 GraphRAG over documents, Phase 3)
        RouterEntry(knowmap_routes.project_router),
        RouterEntry(knowmap_routes.config_router),
        RouterEntry(knowmap_routes.document_router),
        RouterEntry(knowmap_routes.admin_router),
        # MCP egress allowlist
        RouterEntry(mcp_routes.project_router),
        # Member groups (§13.2a) — tenancy-owned, but read by the room ACL
        RouterEntry(member_group_routes.project_router),
        RouterEntry(member_group_routes.group_router),
        # Canvas
        RouterEntry(canvas_routes.router),
        RouterEntry(canvas_template_routes.router),
        RouterEntry(canvas_template_routes.apply_router),
        # Conversation
        RouterEntry(workspace_routes.project_router),
        RouterEntry(workspace_routes.workspace_router),
        RouterEntry(chatroom_routes.workspace_router),
        RouterEntry(chatroom_routes.chatroom_router),
        RouterEntry(room_wakeup_routes.chatroom_router),
        RouterEntry(class_flow_routes.chatroom_router),
        RouterEntry(message_routes.chatroom_router),
        RouterEntry(message_routes.message_router),
        RouterEntry(observation_routes.observation_router),
        RouterEntry(attachment_routes.chatroom_router),
        RouterEntry(attachment_routes.attachment_router),
        RouterEntry(tus_routes.router),
        RouterEntry(guest_routes.router),
        RouterEntry(search_routes.router),
        RouterEntry(export_routes.chatroom_router),
        RouterEntry(export_routes.export_router),
        # Research data export ([R33.10])
        RouterEntry(research_export_routes.workspace_router),
        RouterEntry(research_export_routes.export_router),
        # Workflow
        RouterEntry(workflow_routes.workspace_router),
        RouterEntry(workflow_routes.workflow_router),
        RouterEntry(workflow_routes.run_router),
        # Prompt studio (assistant + templates, §29)
        RouterEntry(prompt_studio_routes.me_router),
        RouterEntry(prompt_studio_routes.org_router),
        RouterEntry(prompt_studio_routes.admin_router),
        RouterEntry(prompt_studio_routes.project_router),
        RouterEntry(prompt_studio_routes.session_router),
        # Skills (§31) — four scope routers plus the separate binding path
        RouterEntry(skills_routes.agent_router),
        RouterEntry(skills_routes.project_router),
        RouterEntry(skills_routes.org_router),
        RouterEntry(skills_routes.admin_router),
        RouterEntry(skills_routes.binding_router),
        RouterEntry(skills_routes.bundle_router),
        # Notifications
        RouterEntry(notification_routes.router),
        # Orchestration
        RouterEntry(orchestration_routes.router),
        # WebSockets
        RouterEntry(ws_project.router),
        RouterEntry(ws_user.router),
        RouterEntry(ws_canvas.router),
        RouterEntry(ws_chatroom.router),
        RouterEntry(ws_workflow_runs.router),
        RouterEntry(ws_rag_configs.router),
        RouterEntry(ws_graphrag.router),
        RouterEntry(ws_knowmap.router),
        RouterEntry(ws_admin_tail.router),
        RouterEntry(ws_prompt_assistant.router),
    ]


def get_router_registry() -> list[RouterEntry]:
    """Return the full router registry (built lazily on first call)."""
    return _build_registry()


__all__ = ["RouterEntry", "get_router_registry"]
