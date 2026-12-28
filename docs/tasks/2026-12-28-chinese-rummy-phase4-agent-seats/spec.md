---
type: feature
status: approved
created: 2026-12-28
requirements: [R15.28, R30.39, R30.51, R30.52, R30.53, R30.54, R30.56, R33.10, R34.06]
depends_on: []
---

# Chinese Rummy phase 4: agents that hold a seat and play their own turns

## 1. Summary

A Chinese Rummy round today seats only the connected human participants of a room. This
phase lets a bound agent hold a seat as a player: it is dealt a rack, it is woken when its
turn starts, and it plays or draws through tools that reach the same game service the
human routes use, with a short sentence to the room explaining the move. The game type
decides whether agent seats are allowed at all, and the room creator decides which bound
agents take one. A seated agent in the peer classroom role keeps the existing teacher
review of [R34.06]: its move is proposed inside its held reply, the teacher agent reviews
move and sentence together, and the platform plays exactly the approved move. Agents
reading the room, seated or not, are shown every seat's tiles, as human readers already
are. The motivating classroom configuration is two students, a teacher agent (TA) and a
seated peer agent (SA) dealt into a three-seat deal.

## 2. Goals and Non-goals

**Goals**
- A game type can allow agent seats; a room creator can mark a non-observer binding as a
  game player; a round started in that room deals that agent a seat.
- A seated agent is woken when its turn starts and can play or draw through tools, the
  move judged by the same engine and recorded the same way as a human's.
- A seated peer agent's move is played only after the teacher agent approves it.
- Agents see every seat's tiles; a seated agent knows which seat is its own.
- The board, the research export and the dashboard identify an agent seat as an agent.

**Non-goals**
- A solver that plays for the agent, or hints from the solver in the agent's context.
- A shorter turn clock or an immediate automatic draw when an agent fails to move
  (Q-4: the existing turn deadline applies unchanged).
- Agents seeing a staged arrangement or the draw pile.
- Seats for observer bindings, and an agent taking a seat mid-round (the roster stays
  pinned at start, [R30.51]).
- Changes to the peer review pipeline itself beyond carrying the proposed move.
- Phase 2 Part B (three-component deals), which stays blocked on research data.
- New deal sets: the shipped three-seat deals are used as they are.

## 3. Clarifications

| ID | Question | Decision | Rationale |
|---|---|---|---|
| Q-1 | Who decides the agent's move? | The language model, through a play or draw tool; a refused play costs the turn as for a person. | The agent behaves like a classmate, which is what the study observes; a solver would be strong and not an agent's behaviour. |
| Q-2 | Does the agent explain its move in the room? | Yes, one short sentence with the move. | It narrates the move as a classmate would and gives the room something to discuss. |
| Q-3 | Who decides which agents take a seat? | The game type allows agent seats; the room creator marks individual bindings as players. Not tied to a classroom role. | A type cannot name agents, which are bound per room; the user asked that participation not be hard-wired to the peer role. |
| Q-4 | What happens when the agent does not move? | The turn deadline passes it with the existing automatic draw. | No new mechanism; the user accepted the wait. |
| Q-5 | How does a seated peer agent's move relate to teacher review? | The review pipeline is unchanged: the peer privately proposes the move inside its held reply, the teacher agent decides on move and sentence together, and the platform plays the approved move on the peer's seat. A rejected or expired review plays nothing. | The user asked to keep the peer's full review by the teacher and not to change the pipeline. |
| Q-6 | Which hands do agents see? | Every seat's tiles, for every agent reading the room, seated or not. Staged arrangements and the pile stay hidden. | The user chose the same openness humans have; it also lets the teacher agent judge a proposed move. |
| Q-7 | Minimum humans when agents are seated? | At least one human; the seat count rules of [R30.51] apply to the whole roster. | The user chose to allow one student with agents. |
| Q-8 | Should this wait for the in-progress Rummy phase 1 and 2 dossiers? | No dependency. | Their remaining work is manual verification and the data-blocked Part B; no code is edited concurrently. |
| Q-9 | Spec review before building? | The user asked to start implementing directly, which is taken as approval of this dossier. | Recorded so the approval gate is explicit. |

## 4. Current State

**Roster and seats.** `GameService.start_for_activation` takes the roster from
`_roster`, shuffles it with the seed and creates one activity session per subject
(`backend/contexts/activities/application/game_service.py:138-192`, `:343-351`). The
default roster source is `PlatformActivityEvents.connected_participants`, the connected
humans minus the room creator (`backend/contexts/activities/application/platform_events.py:62-84`),
shared with the completion wake and the room-group ballot. `ensure_session` stores
`subject_is_guest` from `is_guest_subject`, so any non-guest id is a user
(`backend/contexts/activities/application/session_service.py:314-351`). The subject kind
columns carry CHECK constraints limited to `user` and `guest`
(`backend/alembic/versions/0098_guest_identity_columns.py:45-69`); `subject_user_id` has no
foreign key (`backend/contexts/activities/infrastructure/tables.py:104-114`). A fixed deal
refuses a roster whose size differs from its seat count
(`backend/contexts/activities/domain/game/deals.py:111-115`); the shipped deals are all
three-seat.

**Moves.** Plays, staging and draws go through HTTP routes that take
`subject_id=principal.user_id` (`backend/app/api/v1/activity_games.py:361-452`), then the
facade (`backend/contexts/activities/interfaces/facade.py:845-892`) and `GameService`
(`game_service.py:225-341`). `_seat_of` maps the subject to its seat
(`game_service.py:375-380`). The route dispatches `dispatch_game_updated` after commit
(`activity_games.py:365-367`, `:397-399`, `:450-451`); nothing in the service or facade
does. Turn expiry is lazy, resolved at the next read or write (`game_service.py:9-11`,
`:395-419`). Each turn records one submission with no signal or wake
(`backend/contexts/activities/application/submission_service.py:313-355`).

**Agents.** Agents read the game only through the activity-state block, which never
renders a rack (`backend/contexts/agents/application/runtime/activity_context_provider.py:508-565`).
The only activity tools are `start_activity`, `end_activity` and `close_class`, gated by a
room grant (`backend/contexts/agents/application/runtime/activity_tools.py:184-202`). A
peer binding's registry is cut to read-only tools and its reply is held for review
(`backend/contexts/agents/application/runtime/turn_engine.py:3496-3501`, `:4094-4121`); the
teacher's review turn decides it and, on approve or modify, the engine posts the message
after commit (`turn_engine.py:4540-4593`; `backend/contexts/conversation/application/peer_review_service.py:144-215`).
No trigger fires when a game turn changes hands; platform wakes go through
`enqueue_platform_wake` (`backend/app/wiring/platform_wakes.py:42-60`).

**Bindings.** Per-binding grants live on `chatroom_agents`
(`backend/contexts/conversation/infrastructure/tables.py:105-170`); the draft-access grant
is the closest exemplar of a creator-only per-binding switch
(`backend/app/api/v1/chatrooms.py:1089-1144`).

**Readers.** The board names seats through `seatNames`, which already merges agent names
(`frontend/src/slices/conversation/views/ChatroomView.vue:1570`;
`frontend/src/slices/activities/components/GameBoard.vue:91-95`). `SeatOut` has no agent
marker (`frontend/src/shared/api-client/models/SeatOut.ts:6-12`). The research export
labels each seat `user` or `guest` (`backend/contexts/conversation/application/research_export_builder.py:860-863`).

## 5. Design

### Options considered

**Option A, a seat as a new subject kind.** An agent seat is an activity session whose
subject is the agent id with kind `agent`. The engine, move log, attempts and submissions
are reused unchanged; readers that assume a person check the kind.

**Option B, a parallel seat table for agents.** Agent seats outside activity sessions.
Rejected: every game read, the export and the turn records would branch on two seat
sources.

**Peer moves, option P1, play on approval.** The peer's tool records the proposed move in
its held reply's metadata; the teacher's review block shows it; on approve or modify the
engine plays the recorded move after posting. **Option P2, a second peer turn after
approval** with write tools. Rejected: an extra model call inside a 180-second turn, and
the move played could differ from the one approved.

### Decision

Option A with P1. The agent's move reaches `ActivitiesFacade.play_game` and `draw_game`,
the same calls the routes make, so the rules exist once. A new platform trigger,
`game_turn`, wakes the seated agent whose turn starts; it is dispatched from one wiring
helper called after every commit that can change the turn (route play, draw and
expiring read, the agent tools, the peer approval, and the activation start). What was
given up: a move that fails or is rejected costs the agent its turn time (Q-4).

## 6. Detailed Changes

- **Backend, activities.** `GameConfig.agent_seats: bool = False`, canonical form omits it
  while false. `SubjectKind.AGENT`; `ensure_session` accepts an explicit kind. The roster
  is the connected humans plus, when the type allows agent seats, the agents returned by a
  new roster port (`agent_players`), with at least one human. `Participant`, `SeatView`
  and the game state carry `is_agent`. The agent view of the game includes every seat's
  tiles and states the reader's own seat.
- **Backend, conversation.** `chatroom_agents.plays_games`, set by
  `ChatroomService.set_agent_game_seat` (creator only, refused for observer bindings) and
  read by `game_seat_agents(chatroom_id)`. The peer review block carries the proposed move
  so the teacher sees it.
- **Backend, agents runtime.** New `game_tools.py` with `play_game_tiles` and
  `draw_game_tile`, offered only while the agent holds the seat on turn. For a peer they
  validate and record a proposal instead of writing, and are allowed through the peer's
  read-only restriction. The engine applies an approved proposal after posting the
  reply. The activity-state block renders every rack and marks the reader's seat.
- **Backend, orchestration and wiring.** `game_turn` joins the platform triggers and wake
  reasons. `wake_game_seat(chatroom_id, activation_id)` reads the game and, when the seat
  on turn is an agent, enqueues its wake once per game version.
- **Migration 0118.** Adds `chatroom_agents.plays_games` and widens the subject and
  producer kind CHECKs to include `agent`. Reversible: the downgrade drops the column and
  restores the CHECKs after deleting nothing (it refuses when agent rows exist).
- **API contract.** `PATCH /api/chatrooms/{id}/agents/{agent_id}/game-seat` with
  `{granted}`; `plays_games` on the creator's binding view; `is_agent` on `SeatOut`;
  `agent_seats` accepted in `game_config`. `gen:api` rerun.
- **Frontend.** Board: an agent badge on agent seats and the turn line. Room settings: a
  per-agent "plays in games" switch for normal bindings. Type form: an "allow agent
  seats" switch for game types. Locale keys in en and zh-TW.
- **Content.** The Rummy agent pack prompts state open hands, the seat and the move
  tools; the course pack types allow agent seats.

## 7. NFR Checklist

- [x] i18n: new board, settings and form strings go through `$t()` in en and zh-TW.
- [x] Audit log: `chatroom.agent_game_seat_changed` for the switch; the agent tools use the
  existing `mcp.tool_invoked` trail.
- [x] Tenant isolation: the new route uses `resolve_room_access` and
  `ensure_room_creator`; the tools act only on the agent's own room and own seat.
- [x] Error handling UX: the switch reports failure with the existing toast; a start
  refused for seat count names the count as today.
- [x] Performance: one extra binding query at start; the wake is one job per turn.

## 8. Security Considerations

The new write surface is model-driven tool calls. The tools take no room, activation or
seat identifiers: all are resolved server-side from the turn's room and the agent's own
seat, and the move is validated by the engine. Tile ids in the arguments are checked by
the engine against the table and the agent's rack. A participant may persuade an agent to
play badly, which is bounded to the agent's own tiles and turn. Showing racks to agents
changes [R30.52]: rack tiles now reach the provider of every agent reading the room; this
was decided by the user (Q-6) and is recorded in the SRS delta. No rack tile is added to
broadcasts, audit events or logs.

## 9. Quality Notes

- **Existing debt.** Game broadcasts live in the route layer only; this phase routes the
  new wakes through one wiring helper instead of copying them into each caller.
- **Patterns to follow.** Per-binding grant: draft access (`chatrooms.py:1089-1144`,
  `chatroom_repo.py:780-835`). Agent tools: `activity_tools.py` (fail closed, event sink
  drained after commit, audit on the `mcp.tool_invoked` trail). Platform wake:
  `platform_wakes.py`.
- **Reuse inventory.** `ActivitiesFacade.play_game`/`draw_game`/`read_game`;
  `GameService._seat_of`; `canonical_set`; `dispatch_game_updated`;
  `enqueue_platform_wake`; `seatNames`; `useToast`; `SSwitch`.

## 10. Risks and Rollback

A slow model or teacher review can spend the 180-second turn; the deadline then draws,
which is the chosen behaviour. A duplicated wake is collapsed by the job id per game
version. Rollback: turn the room switch off (no agent is seated in a new round); the
migration downgrade drops the column.

## 11. Acceptance Criteria

- [ ] AC-1: A game type stores `agent_seats`; it is false by default and the type form can turn it on for game types.
- [ ] AC-2: The room creator can set and clear "plays in games" on a normal binding; an observer binding and a non-creator are refused.
- [ ] AC-3: With agent seats allowed and one binding playing, a round deals a seat to that agent; with the type disallowing them, the agent gets none.
- [ ] AC-4: A round with one connected human and one seated agent starts; a round with no human is refused.
- [ ] AC-5: When the turn passes to an agent seat (start, play, draw, expiry), exactly one `game_turn` wake is enqueued for that agent per game version.
- [ ] AC-6: A seated non-peer agent's `play_game_tiles` commits a valid play, and an invalid one is a penalty draw recorded as an attempt; `draw_game_tile` draws; both refuse when it is not the agent's turn.
- [ ] AC-7: A seated peer agent's tool call writes nothing; the proposal is shown in the teacher's review block; on approve or modify the move is played on the peer's seat after the message is posted; on reject nothing is played.
- [ ] AC-8: The activity-state block shows every seat's tiles to any agent and marks the reader's own seat; staging and the pile stay hidden.
- [ ] AC-9: The board marks an agent seat with an agent badge, including on the turn line.
- [ ] AC-10: The research export labels an agent seat's kind `agent` and its submissions as the agent's; the dashboard does not list an agent as a student.
- [ ] AC-11: Migration 0118 upgrades and downgrades cleanly.
- [ ] AC-12: The Rummy pack prompts describe open hands and the seat; the course types allow agent seats.
- [ ] AC-13: On staging, a room with two students, a TA and a seated SA plays a round in which the SA proposes, the TA approves and the move appears on the board.

## 12. Test Plan

AC-1, AC-3, AC-4: unit tests of `GameConfig` and `GameService` with a fake roster port.
AC-2: route tests in the chatrooms suite and a db-tier repository test. AC-5: unit test of
the wiring helper with a fake queue. AC-6, AC-7: unit tests of `game_tools.py` and the
engine's approval hook with fakes; a db-tier test for an agent play. AC-8: context
provider tests. AC-9: `GameBoard.test.ts`. AC-10: export builder and dashboard tests.
AC-11: CI migration job. AC-12: `test_agent_example_packs.py`. AC-13: manual staging run.

## 13. SRS Delta

Amend [R30.51], second sentence, to read: "Its roster is pinned at start as the human
participants other than the room creator who are connected at that moment, together with
the agents seated by [R30.58], with at least two seats and at least one human; without
seated agents at least two humans are required."

Amend [R30.52], replace the sentence beginning "Agents are not readers in this sense" with:
"An agent reading the room is shown every seat's tiles as a human reader is, never a
staged arrangement and never the pile beyond its count ([R30.54])."

Amend [R30.54], replace "It carries no rack tile values." with "It lists every seat's
tiles and, for a seated agent, which seat is its own."

Amend [R30.39], first sentence, to add after "anonymous guest session, [R5.04])": "or, for
a game seat only, one seated agent ([R30.58])".

Add [R30.58]: "**Agent seats.** A game type may allow agent seats. The room creator may
mark a bound agent that is not an observer as a game player. A round started in a room
under a type that allows agent seats seats every such agent besides the human roster. A
seated agent is woken when its turn starts, at most once per game version, and plays or
draws through tools that apply the rules of [R30.51] to its own seat, with one short
sentence to the room. A seated peer binding's move is proposed inside its held reply and
is played only when the teacher binding approves or modifies that reply ([R34.06]); a
rejected or expired reply plays nothing and the turn deadline applies. The board marks an
agent seat, and the research export records its subject kind as `agent`."

Amend [R34.06], second sentence, to read: "Its turn streams nothing to the room and is
offered only read-only tools, except that a seated peer may propose its game move
([R30.58])."

Amend [R15.28], append: "When a game turn passes to a seated agent, that agent is woken
with a platform notice; this wake is explicit on the same terms."

## 14. Open Questions

None.

## 15. Deviation Log

## 16. Follow-ups
