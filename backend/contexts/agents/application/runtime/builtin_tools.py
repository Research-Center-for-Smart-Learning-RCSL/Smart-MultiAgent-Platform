"""Built-in + MCP tool assembly for the turn registry (K.5).

K.2's ``tool_registry`` deliberately stayed infra-free and left ``web_search`` /
``file`` / ``code_exec`` / MCP as ``extra`` tools "injected by their own wiring
(sandbox lands in K.5)". This module IS that wiring — the first production caller
of the orphaned factories ``egress_proxy_client_from_settings`` (web-search
egress), ``search_adapters.build_registry`` (provider map), and
``docker_runsc_sandbox_from_settings`` (the gVisor runner).

It turns the existing built-in tool façades (``WebSearchTool`` / ``FileTool`` /
``CodeExecTool``) and the agent's MCP bindings into uniform ``Tool`` objects the
turn loop dispatches. Each tool's ``invoke`` returns a ``ToolResult`` and never
raises into the loop — a missing search key or a sandbox fault surfaces as an
``is_error`` result the model can read, not a turn-aborting exception.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.agents.application.runtime.tool_registry import (
    ARTIFACT_SKIP_KEY,
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACT_TOTAL_BYTES,
    MAX_ARTIFACTS_PER_TURN,
    Tool,
    ToolResult,
    artifact_size_bytes,
    clip_tool_output,
)
from contexts.agents.domain.errors import ArtifactTooLarge
from contexts.agents.domain.mcp import SearchResult
from contexts.agents.domain.models import Agent, AgentTool, AgentToolType
from shared_kernel.db.faults import is_infrastructure_error

if TYPE_CHECKING:
    # Type-only: `activity_tools` imports this module's result-shaping helpers at
    # call time, so a runtime import here would be a cycle. `from __future__ import
    # annotations` keeps the signature below a string.
    from contexts.agents.application.runtime.activity_tools import ActivityControlContext
    from contexts.agents.application.runtime.canvas_tools import CanvasWriteContext
    from contexts.agents.application.runtime.draft_tools import DraftAccessContext
    from contexts.agents.application.runtime.observer_tools import ObservationPresentationContext

logger = logging.getLogger(__name__)


def _audit_losses(db: AsyncSession) -> int:
    """Snapshot of this session's lost-audit-row count, for bracketing one call.

    The three façade tools (`web_search`, `file`, `code_exec`) write their own
    `mcp.tool_invoked` row several frames below the code that shapes the result the
    model sees, and an isolated emit reports failure by return value. Bracketing the
    counter is what lets those results carry the same notice the MCP and function
    paths carry, without threading a flag through three tool façades — and it covers
    the next tool added without it having to remember (AC-4).
    """
    from shared_kernel import audit

    return audit.write_failures(db)


def _reraise_if_infrastructure(exc: Exception, tool: str) -> None:
    """Let a platform fault out of a tool's catch-all.

    Each built-in wraps its work in ``except Exception`` so a tool failure cannot
    abort the turn. That is right for a domain failure and wrong for a DB fault:
    these tools read and write on the turn's own shared session, so swallowing one
    hides it from ``ToolRegistry.call``'s classification, keeps the turn buying
    provider tokens against a transaction whose reply can no longer be written, and
    interpolates a SQLAlchemy message — which carries the failing SQL, table names
    and parameter values — straight into the model's context.
    """
    if is_infrastructure_error(exc):
        logger.error("%s hit an infrastructure fault; failing the turn", tool, exc_info=True)
        raise exc


class RagProviderProto(Protocol):
    async def query(
        self,
        *,
        rag_config_id: uuid.UUID | None,
        query_text: str | None = ...,
        query_texts: Sequence[str] | None = ...,
        agent_id: uuid.UUID | None = ...,
        top_k: int | None = ...,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class BuiltinToolDeps:
    """Injectable dependencies — production via :func:`default_builtin_deps`,
    fakes in tests."""

    runner: Any  # SandboxRunner
    proxy: Any  # EgressProxyClient
    adapters: dict[Any, Any]  # {SearchProvider: SearchAdapter}
    cache: Any  # SearchCache
    rate_limiter: Any  # SearchRateLimiter
    rag_provider: RagProviderProto | None = None


def default_builtin_deps() -> BuiltinToolDeps:
    """Wire the production built-in-tool dependencies (composition root)."""
    from contexts.agents.infrastructure.egress_client import egress_proxy_client_from_settings
    from contexts.agents.infrastructure.sandbox.docker_runsc import (
        docker_runsc_sandbox_from_settings,
    )
    from contexts.agents.infrastructure.search_adapters import build_registry
    from contexts.agents.infrastructure.search_cache import RedisSearchCache
    from contexts.agents.infrastructure.search_rate_limiter import RedisSearchRateLimiter

    return BuiltinToolDeps(
        runner=docker_runsc_sandbox_from_settings(),
        proxy=egress_proxy_client_from_settings(),
        adapters=build_registry(),
        cache=RedisSearchCache(),
        rate_limiter=RedisSearchRateLimiter(),
    )


# --------------------------------------------------------------------------- #
# Tool schemas                                                                 #
# --------------------------------------------------------------------------- #

_WEB_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Search query."},
        "top_k": {"type": "integer", "description": "Max results (1–20)."},
        "freshness": {"enum": ["any", "day", "week", "month", "year"]},
    },
    "required": ["query"],
    "additionalProperties": False,
}

_CODE_EXEC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "source": {"type": "string", "description": "Python source to run."},
        "stdin": {"type": "string", "description": "Optional stdin."},
    },
    "required": ["source"],
    "additionalProperties": False,
}

_FILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "op": {"enum": ["list", "read", "write"]},
        "path": {
            "type": "string",
            "description": "Path under /workspace. Bare names are resolved against /workspace, "
            "not against code_exec's working directory.",
        },
        "content": {
            "type": "string",
            "description": "UTF-8 content for write. Required when op is write.",
        },
    },
    "required": ["op", "path"],
    "additionalProperties": False,
}
# `content` is conditionally required, but that conditional is NOT expressed in the
# schema above: Gemini receives `input_schema` verbatim as an OpenAPI-subset
# `parameters` (adapters/gemini.py), which does not carry if/then, and a rejected
# schema is a deterministic 400 that burns every key in the group via rotation. The
# requirement is enforced in the tool instead, where it holds on every provider.


# --------------------------------------------------------------------------- #
# Tool builders                                                                #
# --------------------------------------------------------------------------- #


def _build_web_search_tool(db: AsyncSession, *, agent: Agent, deps: BuiltinToolDeps) -> Tool:
    from contexts.agents.application.tools.web_search import WebSearchTool

    async def _invoke(args: dict[str, Any]) -> ToolResult:
        tool = WebSearchTool(
            agent_id=agent.id,
            project_id=agent.project_id,
            db=db,
            adapters=deps.adapters,
            cache=deps.cache,
            rate_limiter=deps.rate_limiter,
            proxy=deps.proxy,
        )
        losses = _audit_losses(db)
        try:
            results = await tool.search(
                str(args.get("query", "")),
                top_k=int(args.get("top_k", 5) or 5),
                freshness=str(args.get("freshness", "any")),  # type: ignore[arg-type]
            )
        except Exception as exc:
            _reraise_if_infrastructure(exc, "web_search")
            return ToolResult(content=f"web_search failed: {exc}", is_error=True)
        if _audit_losses(db) > losses:
            return _marked_unrecorded(_dump_results(results))
        return ToolResult(content=clip_tool_output(_dump_results(results)))

    return Tool(
        name="web_search",
        description="Search the web (BYO provider) for current information. Returns titles, URLs, snippets.",
        input_schema=_WEB_SEARCH_SCHEMA,
        invoke=_invoke,
    )


def _dump_results(results: list[SearchResult]) -> str:
    return json.dumps(
        [{"title": r.title, "url": r.url, "snippet": r.snippet, "score": r.score} for r in results],
        separators=(",", ":"),
    )


def _build_code_exec_tool(
    db: AsyncSession,
    *,
    agent: Agent,
    deps: BuiltinToolDeps,
    chatroom_id: uuid.UUID | None = None,
    artifact_sink: list[dict[str, Any]] | None = None,
) -> Tool:
    from contexts.agents.application.tools.code_exec import CodeExecTool

    # One per built tool, i.e. one per turn: the ceilings in G.3 are per-turn,
    # so the running totals have to outlive a single call. Held here rather than
    # re-derived from `artifact_sink` on every call, which was quadratic.
    budget = _ArtifactBudget()

    async def _invoke(args: dict[str, Any]) -> ToolResult:
        source = str(args.get("source", ""))
        if not source:
            return ToolResult(content="code_exec requires 'source'", is_error=True)
        tool = CodeExecTool(agent_id=agent.id, runner=deps.runner, db=db, chatroom_id=chatroom_id)
        losses = _audit_losses(db)
        try:
            res = await tool.run(source, stdin=str(args.get("stdin", "")))
        except Exception as exc:
            _reraise_if_infrastructure(exc, "code_exec")
            return ToolResult(content=f"code_exec failed: {exc}", is_error=True)
        meta = res.metadata if isinstance(res.metadata, dict) else {}
        # Collect any artifacts the kernel produced (charts/files) so the turn
        # engine can attach them to the agent's reply. Best-effort, never raises.
        if artifact_sink is not None:
            produced = meta.get("artifacts")
            if isinstance(produced, list):
                fresh = [a for a in produced if isinstance(a, dict)]
                if chatroom_id is not None:
                    await _hydrate_oversized(
                        deps.runner,
                        agent_id=agent.id,
                        chatroom_id=chatroom_id,
                        artifacts=fresh,
                        budget=budget,
                    )
                artifact_sink.extend(fresh)
        body = res.stdout if res.ok else f"{res.stdout}\n[stderr]\n{res.stderr}".strip()
        # Built after hydration, so it can read the skip marks that records (G.4),
        # and appended by `clip_tool_output` itself so the bound stays that
        # function's guarantee rather than this caller's.
        body = clip_tool_output(body or "(no output)", suffix=_artifact_note(meta.get("artifacts")))
        # Surface a kernel restart (state loss) to the model from the structured
        # metadata flag rather than relying on a magic string in stdout.
        if meta.get("restarted"):
            body = "[kernel restarted: in-memory state was lost]\n" + body
        if _audit_losses(db) > losses:
            # `body` is already clipped; `_marked_unrecorded` re-clips, which is a
            # no-op on a string already under the cap and correct if the notice
            # pushes it over.
            return _marked_unrecorded(body)
        return ToolResult(content=body, is_error=not res.ok)

    return Tool(
        name="code_exec",
        # The working directory is the whole contract between this tool and `file`:
        # both mount one volume at /workspace, but the kernel chdirs into the
        # per-chat session dir, so a bare name means different files in each tool.
        # The description is the only place the model can learn that.
        description="Run a Python snippet in a gVisor sandbox (30s cap). State persists across "
        "calls in a chat; loaded data and saved files survive. Your working directory is this "
        "chat's own session directory: `inputs/` holds files from the conversation, and anything "
        "you save to `outputs/` up to 32 MB is returned as an artifact, and the tool result tells "
        "you which files came back. The agent's persistent volume - the "
        "same files the `file` tool sees - is mounted read-only at /workspace; read it by absolute "
        "path (e.g. /workspace/notes.md), and use the `file` tool to write there. Returns "
        "stdout/stderr.",
        input_schema=_CODE_EXEC_SCHEMA,
        invoke=_invoke,
    )


@dataclass(slots=True)
class _ArtifactBudget:
    """Running per-turn artifact totals, carried across `code_exec` calls.

    The ceilings are per-turn (G.3), so the counters have to outlive one call.
    """

    seen: set[str] = field(default_factory=set)
    fetched: int = 0


async def _hydrate_oversized(
    runner: Any,
    *,
    agent_id: uuid.UUID,
    chatroom_id: uuid.UUID,
    artifacts: list[dict[str, Any]],
    budget: _ArtifactBudget,
) -> None:
    """Pull artifacts too large to inline off the kernel, here and now.

    Runs at the exec reply rather than at turn end because the kernel can be
    evicted in between; see docs/agent-tools/G-artifact-transport.md G.2. Bytes
    ride on the descriptor as ``data``; anything not delivered is marked with
    ``ARTIFACT_SKIP_KEY`` so the model's note and the operator log both see it
    (G.4). Never raises: an artifact must not cost the turn its reply.
    """
    for art in artifacts:
        if art.get("b64"):
            continue
        rel = str(art.get("rel_path") or "")
        if not rel or rel in budget.seen:
            # `_persist_artifacts` dedups on rel_path and keeps the first, so
            # fetching a repeat would move up to 32 MB only to discard it.
            continue
        budget.seen.add(rel)
        size = artifact_size_bytes(art)
        name = art.get("filename")
        if size > MAX_ARTIFACT_BYTES:
            # Distinguished from the budget case below: this file could never be
            # delivered at any point in the turn, so the model should shrink it
            # rather than retry.
            art[ARTIFACT_SKIP_KEY] = "too_large"
            logger.warning("artifact %s is %d bytes, above the %d limit", name, size, MAX_ARTIFACT_BYTES)
            continue
        # Checked before the fetch, not after: the point is not to notice the
        # flood but to never move the bytes.
        if len(budget.seen) > MAX_ARTIFACTS_PER_TURN or budget.fetched + size > MAX_ARTIFACT_TOTAL_BYTES:
            art[ARTIFACT_SKIP_KEY] = "budget"
            logger.warning(
                "artifact budget reached for room %s: not fetching %s (%d bytes)", chatroom_id, name, size
            )
            continue
        try:
            data = await runner.fetch_kernel_artifact(
                agent_id=agent_id,
                chatroom_id=chatroom_id,
                path=rel,
                max_bytes=MAX_ARTIFACT_BYTES,
            )
        except ArtifactTooLarge:
            art[ARTIFACT_SKIP_KEY] = "too_large"
            continue
        except Exception:
            logger.warning("artifact fetch raised for %s", rel, exc_info=True)
            data = None
        if data is None:
            art[ARTIFACT_SKIP_KEY] = "unavailable"
            continue
        art["data"] = data
        budget.fetched += len(data)


def _artifact_note(produced: Any) -> str:
    """What this call wrote to ``outputs/``, and what will not be coming back.

    Says *written*, never *returned*: delivery happens later and can still fail,
    and platform text asserting an outcome is the confabulation this note exists
    to prevent. Reads the skip marks `_hydrate_oversized` left, so a file the
    per-turn budget refused is never listed as though it were on its way (G.4).

    Advisory, so it must never raise: it annotates a result it must not be able
    to fail.
    """
    from shared_kernel.storage.sanitize import safe_input_name

    if not isinstance(produced, list):
        return ""
    arts = [a for a in produced if isinstance(a, dict)]
    written: list[str] = []
    too_large: list[str] = []
    withheld: list[str] = []
    unreadable: list[str] = []
    # Only the displayed slice is named; the count below covers the remainder,
    # so the model never reads a complete-looking list that is not complete.
    for art in arts[:MAX_ARTIFACTS_PER_TURN]:
        name = safe_input_name(str(art.get("filename") or "artifact"))
        size = artifact_size_bytes(art)
        reason = art.get(ARTIFACT_SKIP_KEY)
        if size > MAX_ARTIFACT_BYTES:
            too_large.append(f"{name} ({size} bytes)")
        elif reason == "too_large":
            # Found too large on read: the descriptor understated it, so its
            # size would contradict the line it appears in.
            too_large.append(name)
        elif reason == "budget":
            withheld.append(name)
        elif reason:
            unreadable.append(name)
        else:
            written.append(name)
    parts = []
    if written:
        parts.append(f"[wrote to outputs/: {', '.join(written)}]")
    if withheld:
        parts.append(
            f"[not returned, this turn's artifact budget is used up: {', '.join(withheld)}. "
            "They remain in outputs/ inside the sandbox.]"
        )
    if unreadable:
        parts.append(
            f"[not returned, could not be read back from the sandbox: {', '.join(unreadable)}. "
            "Write the file again if the user needs it.]"
        )
    if too_large:
        parts.append(
            f"[too large to return, over the {MAX_ARTIFACT_BYTES} byte limit: "
            f"{', '.join(too_large)}. The file is still in outputs/ inside the sandbox; "
            "write a smaller one if the user needs it.]"
        )
    overflow = len(arts) - MAX_ARTIFACTS_PER_TURN
    if overflow > 0:
        parts.append(f"[and {overflow} further artifact(s) not listed here.]")
    # Leading newline so the caller can append without knowing whether a note
    # is present; `clip_tool_output` does the appending.
    return "\n" + "\n".join(parts) if parts else ""


def _build_file_tool(db: AsyncSession, *, agent: Agent, deps: BuiltinToolDeps) -> Tool:
    from contexts.agents.application.tools.file_tool import FileTool

    async def _invoke(args: dict[str, Any]) -> ToolResult:
        op = str(args.get("op", ""))
        path = str(args.get("path", ""))
        tool = FileTool(agent_id=agent.id, runner=deps.runner, db=db)
        losses = _audit_losses(db)
        try:
            if op == "list":
                # The path guard rejects "/" (only /workspace and below are
                # valid), so an absent/root path lists the workspace root.
                res = await tool.list_(path if path and path != "/" else "/workspace")
            elif op == "read":
                res = await tool.read(path)
            elif op == "write":
                if "content" not in args:
                    # F-20: `str(args.get("content", ""))` made a missing field an
                    # empty write, so a truncated call silently truncated the file
                    # and came back as `written: 0` with no error.
                    return ToolResult(
                        content="file write requires 'content'; the file was not modified.",
                        is_error=True,
                    )
                res = await tool.write(path, str(args["content"]).encode("utf-8"))
            else:
                return ToolResult(content=f"unknown file op {op!r}", is_error=True)
        except Exception as exc:
            _reraise_if_infrastructure(exc, "file")
            return ToolResult(content=f"file {op} failed: {exc}", is_error=True)
        if _audit_losses(db) > losses:
            return _marked_unrecorded(res.stdout or "(ok)")
        return ToolResult(content=clip_tool_output(res.stdout or "(ok)"), is_error=not res.ok)

    return Tool(
        name="file",
        # Deliberately does not promise what `list` returns: op=list executes inside
        # smap/mcp-runtime, which is tag-pinned and deploys independently of this
        # backend. Against a stale image the listing is still bare names, and a
        # description that asserted otherwise would be actively wrong there.
        description="Read/list/write files in the agent's /workspace volume. Paths are rooted at "
        "/workspace. When handing a path to `code_exec`, use the absolute /workspace/... form - "
        "its working directory is elsewhere, so a bare name will not resolve there.",
        input_schema=_FILE_SCHEMA,
        invoke=_invoke,
    )


_FILE_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "What to search the agent's files for."},
        "top_k": {"type": "integer", "description": "Max passages to return (1-20)."},
    },
    "required": ["query"],
    "additionalProperties": False,
}


def _build_file_search_tool(
    db: AsyncSession, *, agent: Agent, deps: BuiltinToolDeps, config: dict[str, Any]
) -> Tool:
    async def _invoke(args: dict[str, Any]) -> ToolResult:
        if agent.rag_config_id is None:
            return ToolResult(
                content="file_search unavailable: no knowledge source configured for this agent.",
                is_error=True,
            )
        if deps.rag_provider is None:
            return ToolResult(content="file_search unavailable: RAG provider not configured.", is_error=True)
        default_top_k = config.get("top_k", 8)
        top_k = min(max(int(args.get("top_k") or default_top_k), 1), 20)
        try:
            ctx = await deps.rag_provider.query(
                rag_config_id=agent.rag_config_id,
                query_text=str(args.get("query", "")),
                agent_id=agent.id,
                top_k=top_k,
            )
        except Exception as exc:
            _reraise_if_infrastructure(exc, "file_search")
            return ToolResult(content=f"file_search failed: {exc}", is_error=True)
        if ctx is None or not ctx.sources or not getattr(ctx, "block", None):
            return ToolResult(content="No matching passages found in the agent's files.")
        return ToolResult(content=clip_tool_output(_format_passages(ctx)))

    return Tool(
        name="file_search",
        description="Search files uploaded for this agent and return relevant passages with citations.",
        input_schema=_FILE_SEARCH_SCHEMA,
        invoke=_invoke,
    )


def _format_passages(ctx: Any) -> str:
    """Render RAG context as numbered passages the model can cite."""
    lines: list[str] = []
    for i, src in enumerate(ctx.sources, 1):
        filename = src.get("filename") or "unknown"
        score = src.get("score", 0)
        lines.append(f"[{i}] {filename} (score: {score})")
    lines.append("")
    lines.append(ctx.block)
    return "\n".join(lines)


AgentToolDeps = BuiltinToolDeps

_FUNCTION_RATE_LIMIT_PER_MINUTE = 60


def _unseal_tool_auth_safe(tool: AgentTool) -> dict[str, Any] | None:
    sealed = tool.config.get("auth") if isinstance(tool.config, dict) else None
    if not sealed or not isinstance(sealed, dict) or not sealed.get("__sealed__"):
        return None
    try:
        from contexts.agents.application.tool_auth import unseal_tool_auth

        return unseal_tool_auth(tool.id, sealed)
    except Exception:
        logger.error("Failed to unseal tool auth for %s", tool.id, exc_info=True)
        return None


def resolve_tool_auth(tool: AgentTool) -> tuple[dict[str, Any] | None, bool]:
    """Resolve a tool's upstream auth, distinguishing 'no auth' from 'unsealable'.

    Returns ``(auth, unsealable)``. ``unsealable`` is True when the tool stores
    sealed credentials that could not be decrypted — callers MUST fail closed
    (surface an error) rather than fall back to an unauthenticated call, which
    the upstream could treat as a different identity.
    """
    sealed = tool.config.get("auth") if isinstance(tool.config, dict) else None
    auth = _unseal_tool_auth_safe(tool)
    unsealable = bool(isinstance(sealed, dict) and sealed.get("__sealed__") and auth is None)
    return auth, unsealable


async def function_egress_allowed(db: AsyncSession, *, project_id: uuid.UUID, url: str) -> tuple[str, bool]:
    """Return ``(host, allowed)`` for a function URL against the egress allowlist.

    Shared by the live function invocation and the reachability probe so the two
    never disagree on host normalization or allowlist semantics.
    """
    from urllib.parse import urlsplit

    from contexts.agents.infrastructure.mcp_repositories import EgressAllowlistRepository

    host = (urlsplit(url).hostname or "").lower()
    allowed = await EgressAllowlistRepository(db).is_allowed(project_id=project_id, hostname=host)
    return host, allowed


_ALLOWED_UPSTREAM_AUTH_NAMES = frozenset({"authorization", "x-api-key", "x-auth-token"})


def _auth_pair(auth: dict[str, Any] | None) -> tuple[str, str] | None:
    if not auth:
        return None
    auth_type = auth.get("type")
    if auth_type == "bearer":
        token = auth.get("token", "")
        return ("Authorization", f"Bearer {token}") if token else None
    if auth_type == "header":
        name = auth.get("name", "")
        value = auth.get("value", "")
        if not name or not value:
            return None
        if name.lower() not in _ALLOWED_UPSTREAM_AUTH_NAMES:
            logger.warning("function auth header name %r not in allowed set, skipping", name)
            return None
        return (name, value)
    return None


# Prepended to a tool result whose invocation could not be recorded. Platform-
# authored and placed *before* the tool's own output, so agent-controlled text
# cannot precede it and forge one of these lines (see `_artifact_note`).
#
# It says the call ran, in as many words: the audit failure makes this an error
# result, and a model reading a bare error on a side-effecting tool retries it.
# Nothing here is the tool's own output, so no detail of the DB failure leaks.
_AUDIT_NOT_RECORDED = (
    "[platform: this call ran and its result below is valid, but the platform could not "
    "record the invocation. Do not repeat the call. Report this to the user.]"
)


def _marked_unrecorded(content: str) -> ToolResult:
    """The result shaping for a call whose `mcp.tool_invoked` row was lost.

    Prepended before the clip, which only ever cuts the tail, so a chatty tool
    cannot truncate the notice away.

    **Always `is_error=True`, regardless of how the call itself went** — per
    `_AUDIT_NOT_RECORDED`, the lost audit row *is* the error, and the notice
    tells the model not to retry. It used to take an `is_error` argument that it
    then ignored, which read as if the callers' `is_error=not res.ok` were being
    honoured; they were not. Taking no argument is the honest signature.
    """
    return ToolResult(content=clip_tool_output(f"{_AUDIT_NOT_RECORDED}\n{content}"), is_error=True)


async def _audit_tool_invoke(
    db: AsyncSession, agent: Agent, tool: AgentTool, mcp_tool: str, *, ok: bool
) -> bool:
    """Record one tool invocation. Returns whether the row was written.

    A caller that would otherwise report success MUST honour a False:
    `mcp.tool_invoked` is the trail of what an agent did with the user's keys and
    the sandbox, and the invariant is that a tool that ran is recorded. Reporting a
    clean success on top of a lost record is the one behaviour this must not have
    (AC-4). The fail-closed call sites ignore the result deliberately — they are
    already returning `is_error`, so there is no success to qualify.
    """
    try:
        from shared_kernel import audit

        return await audit.emit(
            db,
            audit.AuditEvent(
                action="mcp.tool_invoked",
                resource_type="agent",
                resource_id=agent.id,
                metadata={
                    "tool_id": str(tool.id),
                    "reference": tool.mcp_reference(),
                    "tool": mcp_tool,
                    "ok": ok,
                },
            ),
            # Shares the turn's session: a failed insert here would abort the
            # transaction the reply is persisted in.
            isolated=True,
        )
    except Exception:
        # `emit(isolated=True)` handles its own DB failure; reaching here means
        # something above it broke. Error, not warning: on a BYO-key platform a
        # lost invocation record is a hole in the trail, not a nuisance.
        logger.error("Failed to write tool audit event", exc_info=True)
        return False


async def audit_grant_tool_call(
    db: AsyncSession,
    *,
    agent_id: uuid.UUID,
    tool_name: str,
    source: str,
    chatroom_id: uuid.UUID,
    ok: bool,
    extra: dict[str, str] | None = None,
) -> bool:
    """Record one call of a tool that no ``agent_tools`` row produced.

    Not :func:`_audit_tool_invoke`, which records the row's id and MCP reference:
    these tools come from a room grant or a game seat, and ``source`` names which,
    so a reader of the trail is not left looking for a ``tool_id`` that never
    existed. Isolated for the reason every tool audit is. Returns whether the row
    was written; a caller reporting success must honour a False.
    """
    try:
        from shared_kernel import audit

        return await audit.emit(
            db,
            audit.AuditEvent(
                action="mcp.tool_invoked",
                resource_type="agent",
                resource_id=agent_id,
                metadata={
                    "tool": tool_name,
                    "source": source,
                    "chatroom_id": str(chatroom_id),
                    "ok": ok,
                    **(extra or {}),
                },
            ),
            isolated=True,
        )
    except Exception:
        logger.error("Failed to write %s tool audit event", source, exc_info=True)
        return False


# Provider function-name limit both OpenAI and Anthropic enforce (F-12). MCP
# itself allows any of `.`/`:`/etc. in a tool name (Q-3) -- this is the
# composition-time backstop that makes the *runtime* name legal regardless,
# unconditionally, so a pre-existing illegal row or any bypass of bind-time
# validation (agent_service._validate_mcp_tool_name) cannot brick a turn.
_MCP_PROVIDER_NAME_MAX = 64
_MCP_NAME_ILLEGAL_RE = re.compile(r"[^a-zA-Z0-9_-]")


def _mcp_tool_name_from_agent_tool(tool: AgentTool, mcp_tool: str, seen: set[str]) -> str:
    """Provider-legal runtime name for one upstream MCP tool, unique within `seen`.

    `seen` is the caller's turn-scoped set of already-assigned names (across
    every MCP binding on the agent) -- mutated in place so a second call for a
    different `mcp_tool` never collides. This is what makes the registry's own
    dedup-and-drop (tool_registry.ToolRegistry.__init__) unreachable for MCP
    names: collisions are resolved here, deterministically, not discovered
    there and silently dropped.
    """
    prefix = f"mcp__{str(tool.id)[:8]}__"
    sanitized = _MCP_NAME_ILLEGAL_RE.sub("_", mcp_tool) or "_"
    candidate = prefix + sanitized
    if len(candidate) > _MCP_PROVIDER_NAME_MAX:
        # Two upstream names sharing a long common prefix would otherwise both
        # truncate to the same string; key the digest off the full original
        # name so that's astronomically unlikely, then still fall through to
        # the numeric-suffix loop below for a hard uniqueness guarantee.
        digest = sha256(mcp_tool.encode("utf-8")).hexdigest()[:8]
        budget = _MCP_PROVIDER_NAME_MAX - len(prefix) - len(digest) - 1
        candidate = f"{prefix}{sanitized[: max(budget, 0)]}_{digest}"
    final = candidate
    suffix = 2
    while final in seen:
        tail = f"_{suffix}"
        final = candidate[: _MCP_PROVIDER_NAME_MAX - len(tail)] + tail
        suffix += 1
    seen.add(final)
    return final


def _build_mcp_tool_from_agent_tool(
    db: AsyncSession,
    *,
    agent: Agent,
    tool: AgentTool,
    mcp_tool: str,
    runtime_name: str,
    deps: BuiltinToolDeps,
) -> Tool:
    async def _invoke(args: dict[str, Any]) -> ToolResult:
        auth, unsealable = resolve_tool_auth(tool)
        if unsealable:
            # Fail closed: stored credentials exist but could not be unsealed.
            await _audit_tool_invoke(db, agent, tool, mcp_tool, ok=False)
            return ToolResult(
                content=f"mcp tool {mcp_tool} failed: stored credentials could not be unsealed",
                is_error=True,
            )
        try:
            res = await deps.runner.invoke_mcp_tool(
                agent_id=agent.id,
                binding_id=tool.id,
                tool_name=mcp_tool,
                arguments=dict(args),
                project_id=agent.project_id,
                source=tool.mcp_source(),
                reference=tool.mcp_reference(),
                auth=auth,
            )
        except Exception as exc:
            # Before the audit write, as on the function path.
            _reraise_if_infrastructure(exc, f"mcp tool {mcp_tool}")
            await _audit_tool_invoke(db, agent, tool, mcp_tool, ok=False)
            return ToolResult(content=f"mcp tool {mcp_tool} failed: {exc}", is_error=True)
        recorded = await _audit_tool_invoke(db, agent, tool, mcp_tool, ok=res.ok)
        body = res.stdout if res.ok else f"{res.stdout}\n[stderr]\n{res.stderr}".strip()
        body = body or "(no output)"
        if not recorded:
            # Prepended before the clip, so a chatty tool cannot truncate the
            # notice away — the clip only ever cuts the tail.
            body = f"{_AUDIT_NOT_RECORDED}\n{body}"
        return ToolResult(content=clip_tool_output(body), is_error=not res.ok or not recorded)

    # A captured contract (probed via "Test", 2026-07-22-mcp-tool-contract) gives
    # the model the server's real parameter schema and description instead of the
    # permissive fallback; absent one (never tested, or a legacy row) this degrades
    # to exactly today's behaviour -- never an error.
    captured = tool.mcp_captured_tool(mcp_tool)
    description = (
        captured.description
        if captured is not None and captured.description
        else f"MCP tool '{mcp_tool}' from bound server {tool.mcp_reference()}."
    )
    input_schema = (
        captured.input_schema if captured is not None else {"type": "object", "additionalProperties": True}
    )
    return Tool(
        name=runtime_name,
        description=description,
        input_schema=input_schema,
        invoke=_invoke,
    )


def _build_function_tool(
    db: AsyncSession,
    *,
    agent: Agent,
    tool: AgentTool,
    deps: BuiltinToolDeps,
) -> Tool:
    cfg = tool.config
    http_cfg = cfg.get("http", {})
    fn_name = str(cfg.get("name", tool.display_name or f"fn_{str(tool.id)[:8]}"))
    fn_desc = str(cfg.get("description", ""))
    fn_params = cfg.get("parameters", {"type": "object", "additionalProperties": True})

    async def _invoke(args: dict[str, Any]) -> ToolResult:
        from contexts.agents.application.egress import (
            EgressBlocked,
            perform_egress_request,
        )
        from contexts.agents.domain.errors import McpEgressDenied

        url = str(http_cfg.get("url", ""))
        headers = dict(http_cfg.get("headers") or {})
        auth, unsealable = resolve_tool_auth(tool)
        if unsealable:
            # Fail closed: stored credentials exist but could not be unsealed.
            await _audit_tool_invoke(db, agent, tool, fn_name, ok=False)
            return ToolResult(
                content="function blocked: stored credentials could not be unsealed.",
                is_error=True,
            )
        upstream_auth = _auth_pair(auth)
        method = str(http_cfg.get("method", "GET")).upper()

        # Allowlist + fixed-window rate limit + egress-proxy call now live in the
        # shared perform_egress_request (SoC seam); this path keeps its own auth
        # resolution, audit, and message strings.
        try:
            outcome = await perform_egress_request(
                db,
                project_id=agent.project_id,
                method=method,
                url=url,
                proxy=deps.proxy,
                args=dict(args),
                headers=headers,
                upstream_auth=upstream_auth,
                timeout_s=30.0,
                rate_limit_prefix="function",
                rate_limit_per_minute=_FUNCTION_RATE_LIMIT_PER_MINUTE,
            )
        except EgressBlocked as blocked:
            if blocked.kind == "allowlist":
                return ToolResult(
                    content=f"function blocked: host {blocked.host} is not on the project egress allowlist.",
                    is_error=True,
                )
            if blocked.kind == "rate_limit":
                return ToolResult(content="function rate limit exceeded (60/min/project).", is_error=True)
            logger.warning("function rate-limiter unavailable, blocking call", exc_info=True)
            return ToolResult(
                content="function call temporarily unavailable (rate-limiter offline).",
                is_error=True,
            )
        except McpEgressDenied:
            await _audit_tool_invoke(db, agent, tool, fn_name, ok=False)
            return ToolResult(content="function blocked by egress policy.", is_error=True)
        except Exception as exc:
            # Before the audit write: a re-raise fails the turn, and the row would
            # be rolled back with it. `perform_egress_request` reads the egress
            # allowlist from the turn's session, so a DB fault reaches here.
            _reraise_if_infrastructure(exc, "function")
            await _audit_tool_invoke(db, agent, tool, fn_name, ok=False)
            return ToolResult(content=f"function call failed: {exc}", is_error=True)

        ok = outcome.ok
        recorded = await _audit_tool_invoke(db, agent, tool, fn_name, ok=ok)
        if not ok and 300 <= outcome.status < 400:
            content = (
                f"HTTP {outcome.status} — {outcome.redirect_detail}; "
                "retry with that URL if the host is on the allowlist."
            )
        else:
            text = outcome.body.decode("utf-8", "replace")
            content = f"HTTP {outcome.status}\n{text}"
        if not recorded:
            # Before the clip: see the MCP path above.
            content = f"{_AUDIT_NOT_RECORDED}\n{content}"
        return ToolResult(content=clip_tool_output(content), is_error=not ok or not recorded)

    return Tool(name=fn_name, description=fn_desc, input_schema=fn_params, invoke=_invoke)


def build_agent_tools(
    db: AsyncSession,
    *,
    agent: Agent,
    tools: list[AgentTool],
    deps: BuiltinToolDeps,
    chatroom_id: uuid.UUID | None = None,
    artifact_sink: list[dict[str, Any]] | None = None,
    activity_control: ActivityControlContext | None = None,
    activation_event_sink: list[dict[str, Any]] | None = None,
    observation_presentation: ObservationPresentationContext | None = None,
    observation_block_sink: list[dict[str, Any]] | None = None,
    draft_access: DraftAccessContext | None = None,
    canvas_write: CanvasWriteContext | None = None,
    observation_alert_sink: dict[str, Any] | None = None,
) -> list[Tool]:
    """Assemble the agent's enabled tools for one turn.

    Dispatches by ``tool_type`` over the ``agent_tools`` table; disabled rows and
    ``local_shell`` are skipped.

    ``activity_control`` is the one exception to "every tool comes from an
    ``agent_tools`` row" ([R30.37] Q-5): ``start_activity`` and ``end_activity``
    are supplied by a **per-room grant** the room's creator wrote, resolved by the
    caller. The authorising actor for them is the teacher who owns the room, not
    whoever may edit the agent, which is the whole point — and it is why the grant
    confers nothing in any other room the same agent joins. They are otherwise
    ordinary ``Tool`` objects: same registry, same reserved names
    (``BUILTIN_TOOL_NAMES``), same per-turn tool-round cap.

    ``activation_event_sink`` mirrors ``artifact_sink`` — the tools append, the
    turn engine drains after its commit.

    ``observation_presentation`` is the second such exception ([R28.16]) and comes
    from the binding's **role** rather than from a grant or a row: an observer-role
    turn gets ``present_observation``, a normal-role turn never does, in any room.
    The caller resolves it, so this function stays free of the role read.
    ``observation_block_sink`` pairs with it exactly as the activation sink pairs
    with ``activity_control``, except that the tool *replaces* the sink's contents
    — the last call in a turn is the observation.

    ``draft_access`` is the third exception ([R32.03]) and is grant-sourced like
    ``activity_control``: it supplies ``read_drafts`` on a turn whose binding the
    room creator explicitly granted. It carries **no sink**, deliberately — the tool
    is read-only and produces nothing for the engine to drain after commit. It does
    carry the turn's call counter, which is why it is the one context object here
    that is mutable: the per-turn cap belongs to the turn's authorization rather
    than to one built tool object.
    """
    out: list[Tool] = []
    # User LOCAL_FUNCTION tools are collected separately and appended LAST, so the
    # registry's first-registration-wins backstop always keeps a built-in over a
    # same-named user function even if the reserved-name guard ever drifts.
    functions: list[Tool] = []
    # Turn-scoped: collision resolution in _mcp_tool_name_from_agent_tool must see
    # every MCP name assigned so far across every binding on this agent, not just
    # within one binding's own allowed_tools.
    mcp_names_seen: set[str] = set()
    for t in tools:
        if not t.enabled:
            continue
        match t.tool_type:
            case AgentToolType.HOSTED_WEB_SEARCH:
                out.append(_build_web_search_tool(db, agent=agent, deps=deps))
            case AgentToolType.HOSTED_CODE_INTERPRETER:
                out.append(
                    _build_code_exec_tool(
                        db,
                        agent=agent,
                        deps=deps,
                        chatroom_id=chatroom_id,
                        artifact_sink=artifact_sink,
                    )
                )
            case AgentToolType.HOSTED_FILE_WORKSPACE:
                out.append(_build_file_tool(db, agent=agent, deps=deps))
            case AgentToolType.HOSTED_FILE_SEARCH:
                out.append(_build_file_search_tool(db, agent=agent, deps=deps, config=t.config))
            case AgentToolType.HOSTED_MCP:
                for mcp_tool_name in t.mcp_allowed_tools():
                    runtime_name = _mcp_tool_name_from_agent_tool(t, mcp_tool_name, mcp_names_seen)
                    out.append(
                        _build_mcp_tool_from_agent_tool(
                            db,
                            agent=agent,
                            tool=t,
                            mcp_tool=mcp_tool_name,
                            runtime_name=runtime_name,
                            deps=deps,
                        )
                    )
            case AgentToolType.LOCAL_FUNCTION:
                functions.append(_build_function_tool(db, agent=agent, tool=t, deps=deps))
            case AgentToolType.LOCAL_SHELL:
                continue
    if activity_control is not None:
        # Imported here rather than at module scope: `activity_tools` reuses this
        # module's result-shaping helpers, so a top-level import would close the
        # cycle. Same shape as the `CodeExecTool` import above.
        from contexts.agents.application.runtime.activity_tools import build_activity_control_tools

        out.extend(
            build_activity_control_tools(
                db,
                agent=agent,
                control=activity_control,
                event_sink=activation_event_sink,
            )
        )
    if observation_presentation is not None:
        # Lazily imported for the same cycle reason as `activity_tools` above.
        from contexts.agents.application.runtime.observer_tools import (
            build_present_observation_tool,
        )

        out.append(
            build_present_observation_tool(
                db,
                presentation=observation_presentation,
                block_sink=observation_block_sink,
                alert_sink=observation_alert_sink,
            )
        )
    if draft_access is not None:
        # Lazily imported for the same cycle reason as the two above.
        from contexts.agents.application.runtime.draft_tools import build_read_drafts_tool

        out.append(build_read_drafts_tool(db, agent=agent, access=draft_access))
    if canvas_write is not None:
        from contexts.agents.application.runtime.canvas_tools import build_canvas_write_tools

        out.extend(build_canvas_write_tools(db, agent=agent, context=canvas_write))
    return out + functions


__all__ = [
    "AgentToolDeps",
    "BuiltinToolDeps",
    "build_agent_tools",
    "default_builtin_deps",
]
