---
type: feature
status: in-progress
created: 2026-12-14
requirements: [R30.23, R30.25, R30.26, R30.44, R30.46, R30.47, R30.49, R33.10, R15.28]
depends_on: []
---

# Chinese Rummy: a cooperative, turn-based tile game as an activity type

## 1. Summary

Chinese Rummy lets a room of students, registered or guest, play a cooperative adaptation of
Rummikub on tiles that are Chinese character components or characters. Each student holds a
private rack, the team shares a table of sets and a draw pile, and a set is valid when the
tiles form a real character or word according to a lexicon. On a turn a student either plays
at least one tile onto the table, possibly taking existing sets apart and rebuilding them, or
draws. The team wins when every rack is empty. The game exists to give the NSTC study a task
whose discussion arises because the task needs it, instead of a task that one student can
solve alone; the reasoning is in `docs/assessments/chinese-rummy-task-concept.md`. The game
runs inside the existing activities context: it is started and ended like any activation,
records one submission per turn so that the export and dashboard keep working, and keeps each
rack hidden from everyone but its owner. The server is authoritative for every rule.

## 2. Goals and Non-goals

**Goals**
- A room creator, or a teacher agent holding a delegated grant, can start a game type in a
  room, and registered and guest participants can play it from the room view on desktop and
  mobile.
- The server enforces the rules: turn order, tile conservation, set validity against a
  lexicon, a minimum set size, a limit on sets taken apart, a per-turn timer, draws, and the
  end conditions of a round.
- A rack is readable only by its owner. No rack tile value leaves the server through a room
  broadcast, an audit event, a submission payload, the research export, an agent's context
  or a log.
- Each committed turn is one submission, so the dashboard, the activity-state block and the
  research export continue to work, and the export gains a per-game summary and a public move
  log keyed by the round code.
- Difficulty is configurable per type through three constraints chosen for the pilot (minimum
  set size, time limit, limit on sets taken apart), and decks are generated so that they can
  always be completely played.
- The component level and the word level share one engine; the lexicon is supplied at
  deployment and the repository carries only a small fixture lexicon.

**Non-goals**
- The two extensible set levels of the concept note (shared-component groups and word
  chains). Sets in this task have a fixed size and cannot be extended after they are placed.
- An AI agent that plays as a teammate, and the Rummy teacher and analyst prompt packs. The
  platform side must work with a human room creator and with the existing delegated start and
  end tools; the packs are FU-2.
- A wake trigger for a stuck team (FU-1) and a game-specific dashboard view (FU-8).
- Drag and drop. The first interface is selection based and keyboard accessible (FU-4).
- Competitive play between teams, an opening threshold on stroke counts, and any rule that
  limits what players may say.
- Building the lexicon from raw sources inside the application. A one-off converter for the
  research team's derived tables is in scope (M6); the raw sources stay out of the repository.
- Changes to the CRAT type, its packs or its export columns.

## 3. Clarifications

| ID | Question | Decision | Rationale |
|---|---|---|---|
| Q-1 | Which architecture? | A game extension inside the activities context, with server-authoritative state in new tables. Chosen over a form-based reduced round and over a separate bounded context. | The reduced round cannot hold private racks, a draw pile or turns. A separate context would redo the start, end, export and dashboard wiring that activities already provide. User choice, 2026-12-14. |
| Q-2 | Which play mode goes with drawing? | Round-robin turns with a per-turn timer, evaluated lazily. | Drawing only means something when it is tied to a turn: a draw is the move taken when no play is possible. Real-time play lets a draw be free and lets one fast player dominate. Lazy evaluation needs no new sweeper. User choice, 2026-12-14. |
| Q-3 | How is dictionary and word-list data managed? | A read-only data directory mounted at deployment and named by a setting; the repository holds only a small fixture lexicon for tests. | The repository carries no Chinese language data today, and the local sources are CHISE IDS (GPLv2) and a ministry dictionary (CC BY-ND, internal use), which sit badly in a repository whose package metadata says proprietary. User choice, 2026-12-14. |
| Q-4 | Should this dossier depend on `2026-11-10-crat-lab-trial-fixes`? | No `depends_on`. User choice, 2026-12-14, against the recommendation to depend. Consequence recorded in section 10: the work is stacked on the trial-fixes branch, and migration `0116` chains onto `0115`, which exists only there, so the trial-fixes branch must merge first. | The user judged the overlap not worth a hard gate. The gate would only have blocked `/build` until the CRAT retrial closes. |
| Q-5 | Private racks or one shared rack? | A private rack per student. | It is the structure of the original game, it makes each student hold tiles the others cannot see, and it avoids one student directing the rest. User choice, 2026-12-07. |
| Q-6 | Which levels and constraints? | Component and word levels on one engine; minimum set size of three, a time limit, and a limit on sets taken apart. | User choices, 2026-12-07 and 2026-12-14. The opening threshold and communication limits were considered and deferred or rejected in the concept note. |

## 4. Current State

All citations are to the tree at the head of branch `fix/crat-analyst-names` on 2026-12-14.

**Activity types and rounds.** An `ActivityType` row carries `payload_schema`,
`validator_kind`, `validator_config`, `group_config`, `creativity_scoring` and gates for what
agents and the room see (`backend/contexts/activities/infrastructure/tables.py:21-62`). Each
behavioural version is an immutable row in `activity_type_revisions`, which lists exactly
those behavioural fields (`tables.py:243-265`). A room has at most one active activation, by a
partial unique index (`backend/alembic/versions/0050_activity_activations.py:59-62`), and an
activation records a deadline, a brief of at most 200 characters and no other per-round state
(`tables.py:136-183`). Sessions are per subject, user or guest, with one per activation and
subject (`tables.py:85-134`).

**Submissions and validators.** A submission is an append-only whole-payload snapshot validated
against the type's schema, with attempt numbers assigned under a session lock
(`backend/contexts/activities/application/submission_service.py:87-145`,
`session_repo.py:302-310`). In-process validators receive only the payload, the type and a
database handle, never the subject, session, activation or earlier submissions
(`backend/contexts/activities/application/validators/in_process.py:23-25`), and three are
registered (`backend/app/plugins/activity_validators.py:208-231`). No component of the context
holds server-side state that several participants edit over time: there is no turn pointer,
board state or version counter (a search of the context and its routes found none). The nearest
analogue is the group proposal, a shared row locked `FOR UPDATE`, with votes as upserts and lock
order activation before proposal (`backend/contexts/activities/infrastructure/repositories/proposal_repo.py:172-183,433-459`;
`backend/contexts/activities/application/group_proposal_service.py:363-374`).

**Wakes and agent state.** A type without `group_config` is individual
(`backend/contexts/activities/domain/group_consent.py:93-95`), and an individual type receives
the all-submitted wake (`backend/contexts/activities/application/platform_events.py:123-143`)
and an individual progress line in the agent state block
(`backend/contexts/activities/application/activity_context_provider.py:545-557`). A game type
would be individual by default and must be excluded from both. Granted agents start and end
activities through tools bounded by a type allowlist
(`backend/contexts/agents/application/runtime/activity_tools.py:228-412`).

**Realtime and authorisation.** Room events go to one Redis channel with no per-recipient
filtering, so every member, observer and guest receives each frame
(`backend/contexts/conversation/infrastructure/channels.py:37`). Existing private-data patterns
broadcast identifiers and counts and leave bodies to authorised REST reads, with a not-found
answer for anyone not pinned to the data
(`backend/contexts/activities/interfaces/broadcast.py:240-296`;
`group_proposal_service.py:766-780`). There are no event sequence numbers
(`backend/shared_kernel/realtime/pubsub.py:3-8`); the client refetches over REST on reconnect
(`frontend/src/slices/conversation/composables/useChatroomSocket.ts:752-791`). Redis uses a
`volatile-lru` policy, so authoritative state belongs in Postgres
(`deploy/compose/docker-compose.prod.yml:234-241`). The client can send only typing and draft
frames on the room socket (`frontend/src/slices/conversation/views/ChatroomView.vue:1345-1358`).

**Research export and dashboard.** The export bundle (schema version 4) has one CSV per
activity type, whose columns come from the type's payload schema, plus fixed side files
(`backend/contexts/conversation/application/research_export_builder.py:45,344-364,651-663`).
Rounds are separated only by `round_code`, an `a:` code derived from the activation id
(`backend/contexts/activities/domain/subject_code.py:51`). Any other validator output reaches
the export only through `sub_scores_json`. The dashboard is type agnostic and counts valid
submissions per round (`backend/contexts/activities/infrastructure/repositories/submission_repo.py:750-765`).

**Frontend.** An activity plugin receives only a schema, a session key, an `emit` that posts a
submission, a `draft` channel readable by agents, and a translator; it gets no chatroom id and
no socket, and its state is lost when the rail tab or drawer closes
(`frontend/src/slices/activities/sdk/types.ts:54-70,101-103`; `frontend/src/shared/ui/STabs.vue:149-152`).
That contract fits a submit-once worksheet and not a realtime board. The precedent for a
dedicated pane is the lazy canvas panel mounted beside the feed with its own socket path
(`ChatroomView.vue:361-371`; `frontend/src/slices/canvas/composables/useYjsProvider.ts:89-120`).
The desktop rail defaults to 200 pixels (`ChatroomView.vue:1767`), too narrow for a table. The
rail already switches to the activity tab when a round starts (`ChatroomView.vue:929-935`).
There is no drag-and-drop library (`frontend/package.json:35-71`).

**Data.** No Chinese language data, decomposition table, word list or frequency table is
tracked in the repository, and no dependency supplies one (a name and content search of the
tracked files found none). Untracked local files exist under `_projects_documents/`, which
`.gitignore:16` excludes: a CHISE-derived IDS file, ministry dictionaries, and the research
team's derived tables, among them `題庫草稿/T3/exhaustive/pair_table.csv`, which lists 3,903
common characters with their structure, two components, an IDS string and a stroke count. That
table covers two-component characters only, so a minimum set size of three needs
decompositions that the existing tables do not hold.

**Requirements and neighbours.** Activities are specified in §30 of `REQUIREMENTS.md`
(`REQUIREMENTS.md:2303-2356`), whose highest identifier is R30.49. Only `2026-11-10-crat-lab-trial-fixes`
and an unrelated artifact bugfix are open on the board (`docs/tasks/BOARD.md:9-23`). The
trial-fixes dossier adds the round brief (`0114`), the room group (`0115`) and the export round
columns, all on the current branch; the latest migration is
`backend/alembic/versions/0115_room_group_proposals.py:35`.

## 5. Design

### Options considered

**Option A, game extension inside the activities context.** New tables hold the game, each
participant's hand and a move log, and a new service enforces the rules. The game is an
activation of a type whose `game_config` is set, so start, end, deadline, sessions, submissions,
export and dashboard are reused. The frontend adds a board panel beside the feed, as the canvas
does. Cost: the largest option, with a new migration, a rule engine, an API family and a board.

**Option B, a form-based reduced round.** The team submits a list of sets for a fixed pool
through an ordinary type. Cost: smallest. But the validator cannot see the pool or the
subject, so it cannot check tile usage, and there are no private racks, draws or turns, which
are the point of the design.

**Option C, a separate bounded context.** A `games` context with its own lifecycle. Cost:
cleanest boundary, but the start, end, deadline, export and dashboard integrations must be
rebuilt or bridged, and agents' delegated control is keyed to activity types.

### Decision

Option A (Q-1). The activities context already owns the lifecycle, the participant model with
guests, the export and the agent grants, and a game fits as an activation whose type carries a
game configuration. What is given up is purity of the context: it gains a rule engine that
does not use the existing validator path, which is why the engine is kept in its own domain
package and reached through the facade. Option B was rejected because it removes the features
the study depends on.

The design below fixes the points the code analysis showed to be load-bearing.

**D-1, type marker and configuration.** `activity_types` and `activity_type_revisions` gain a
nullable `game_config` JSONB column. Its presence marks a game type. Its fields are the tile
unit (`component` or `character`), `min_set_size` (2 to 4), `max_dismantles` (null or a
positive integer), `turn_seconds`, `rack_size`, and a `lexicon` key naming the pack to use. It
is a behavioural definition field: an edit bumps the version, is kept in the revision and is
refused while an activation is live, like `group_config` (`tables.py:51-55`). Unlike
`validator_config` it is shown to participants, since it states the rules. `is_individual_type`
returns false for a game type, which removes the all-submitted wake and the individual progress
line (`group_consent.py:93-95`, `platform_events.py:138`, `activity_context_provider.py:557`).

**D-2, state and tables.** Three tables are added in migration `0116`.
`activity_games` has one row per activation with status, a monotonic `version`, the table sets,
the ordered draw pile, the turn seat and its deadline, the dismantles used, the deck seed, the
lexicon version and the end reason. `activity_game_hands` has one row per game and session with
the seat and the rack. `activity_game_moves` is append-only and records, for each play, draw or
automatic pass, the sets added and taken apart and the tile count placed. Tile identities are
integers unique within a game. The pile and the hands are never part of a shared read model:
the repository exposes a public view without the pile and a locked engine view with it, and a
hand is read only by session. A drawn tile's identity is never written to the move log.

**D-3, engine.** A pure domain package implements deal, play, draw, turn expiry and end
detection. A play proposes the whole next table as a list of tile-id sets, as in the original
game. It is accepted when, in order: it is the player's turn and the base version matches; every
tile id on the old table is still on the new table; every newly placed tile comes from the
player's rack and at least one does; every set is at least `min_set_size`, at most a fixed cap,
and valid in the lexicon; and the sets taken apart, meaning old sets that no longer appear
unchanged, do not exceed the remaining dismantle allowance. A draw is allowed on the player's
turn, moves the top pile tile to the rack and ends the turn, and with an empty pile it is a pass.
Turns pass in roster order and skip empty racks. A turn past its deadline is replaced by an
automatic draw when the next request for the game is processed, so no sweeper job is added. The
round ends when every rack is empty, at the activation deadline, or when the pile is empty and
every holder of tiles has passed once in a row.

**D-4, lexicon.** The engine depends on a port that answers whether a multiset of component
values, or an ordered sequence of character values, is valid and what it forms, and which also
supplies stroke counts and frequency ranks when present. The adapter reads a pack from the
directory named by a new setting and validates it at load. A pack may declare tile equivalence
groups, for example 亻 and 人, so the engine compares canonical values. When no pack is
configured, starting a game type fails with a clear error and nothing else changes, matching how
packs are optional elsewhere (`REQUIREMENTS.md:2341`). The deck generator draws sets from the
lexicon so that the whole deck partitions into valid sets, and it is seeded so that a deal is
reproducible. Decoys are a later refinement of the generator.

**D-5, roster.** One game per activation, for the room. The roster is pinned at start as the
human participants other than the room creator who are connected at that moment, following the
voter set of the room group (`REQUIREMENTS.md:2356`), and a start with fewer than two is refused.
A participant who arrives later sees the public view only. The room creator and agents never
hold a rack.

**D-6, API.** Three endpoints under the room, in a new router that calls the facade: read the
state (the public view plus the caller's own rack), submit a play with the base version and the
proposed table, and draw with the base version. Errors are RFC 7807 with distinct codes for a
version conflict, a turn violation and each rule violation. Reads answer not found for a caller
who is not a participant of the room and never expose another participant's rack. Writes are
rate limited per user with the existing `check_raw` helper. After a commit the service
publishes `activity.game.updated` on the room channel carrying the activation id and the
version only, and clients refetch. The client resynchronises on every socket open, and the
turn timer is advanced by a state read that a client triggers when it sees the deadline pass.

**D-7, submissions and export.** Each committed play, draw or automatic pass writes one
submission in the acting participant's session through a new recording path that skips the room
echo, the creativity judge and the wake checks, with a fixed payload of the turn number, the
action and public counts. A registered `game_turn` validator checks the payload shape, so every
committed turn counts as valid for the dashboard. The export adds `game_summary.csv`, one row per
game with round and room codes, roster size, result, turns, draws, passes, dismantles, duration,
end reason, configuration snapshot and lexicon version, and `game_moves.csv`, the public move
log with subject codes. The schema version becomes 5. No rack content is exported.

**D-8, agents.** The start and end tools work unchanged because a game type is an activity
type. The activity-state block gains a game section with counts only and the sets on the table,
within the existing bounds. No wake is added in this task.

**D-9, frontend.** The activities slice gets a board component set, a composable that holds the
local staging of tiles, a Vue Query hook for the game state, and a socket handler for the update
event that invalidates the query. The panel opens as a split pane beside the feed, following the
canvas, and fills the screen on mobile; the activity tab shows a compact status and a control to
open it. The started event's type block is extended with the non-confidential game rules so that
the panel can be chosen and the rules shown. Strings are in the `activities` namespace in both
locales with a parity test.

## 6. Detailed Changes

**Backend** (migration required: yes, `0116`, reversible per section 10)
- `backend/alembic/versions/0116_activity_games.py` and `backend/app/db_registry.py`: the
  `game_config` columns and the three tables.
- `backend/contexts/activities/domain/game/`: value objects, engine, deck generator, lexicon
  port, errors. `domain/models.py`: `ActivityType.game_config`. `domain/group_consent.py`:
  `is_individual_type`.
- `backend/contexts/activities/infrastructure/`: tables, `repositories/game_repo.py`, a
  file-based lexicon adapter.
- `backend/contexts/activities/application/`: `game_service.py`; `type_service.py` validates
  `game_config`; `submission_service.py` gains the game-turn recording path;
  `activity_context_provider.py` renders the game section.
- `backend/contexts/activities/interfaces/`: facade methods, the `activity.game.updated`
  broadcast, error mapping.
- `backend/app/api/v1/activity_games.py`; `backend/app/plugins/activity_validators.py`
  (`game_turn`); `backend/app/config/settings.py` (lexicon directory).
- Export: `research_export_builder.py`, the repository read, the facade and the worker
  mapping (the four places named in the analysis).
- Examples: a course file with game types, and the catalogue loader accepting `game_config`,
  which it currently rejects as an unknown field (`backend/contexts/activities/infrastructure/examples/catalogue.py:136-138`).
- A one-off converter from the research tables to the lexicon pack format under `backend/smap/`.

**API contract.** Three new endpoints and the extended started event. `openapi.json` and the
generated client must be regenerated (`pnpm run gen:api`): yes.

**Frontend.** `frontend/src/slices/activities/`: components, composable, query hook, API
wrapper, store field for the game version, locale keys and tests;
`conversation/composables/useChatroomSocket.ts` for the event and the reconnect resync;
`ChatroomView.vue` for the lazy panel mount.

**Deploy and config.** A setting for the lexicon directory and a read-only mount in the staging
compose overlay, documented in `docs/operations.md`.

**Milestones.** M1 engine, deck generator, lexicon port and fixture (pure, no database). M2
migration, repository, service, facade, type configuration. M3 API, realtime, authorisation,
rate limit and the leak tests. M4 submission bridge, export, agent state block, the course file
and deployment setting. M5 frontend. M6 the lexicon converter, staging data mount and manual
verification with real data. M1 to M4 are sequential; M5 starts once M3 fixes the contract; M6
can run alongside M4.

## 7. NFR Checklist

- [ ] i18n: every string in the board and the activity tab through `$t()`, in `en` and
  `zh-TW`, with a parity test for the new keys.
- [ ] Audit log: game start, end and turn expiry are recorded with counts and identifiers,
  never tile values or rack counts per person.
- [ ] Tenant isolation: every endpoint resolves room access through the existing helpers, and a
  cross-room or cross-project request is answered not found.
- [ ] Error handling UX: loading, empty, conflict and rule-violation states in the board, each
  mapped from an error code to a message, and a reconnect state.
- [ ] Performance: a game has at most ten participants and a table of a few dozen tiles; a play
  triggers one small refetch per client; the game row lock is held for one short transaction;
  payloads and set counts are bounded.

## 8. Security Considerations

The feature touches WebSocket events, participant input and agent context, so the surfaces are
walked here.
- **Hidden state.** Racks are the sensitive data. The room channel has no per-recipient
  filtering, so racks never travel on it. Racks are read only through the authorised REST read,
  by session, with not found for anyone else. The same rule keeps racks out of audit metadata,
  submission payloads (and so `agent_digest`, which falls back to a payload dump,
  `backend/contexts/activities/domain/agent_digest.py:28-30`), the echo message, the export, the
  agent state block and logs. AC-9 tests this by scanning every serialised output of a seeded game
  for unplayed rack values.
- **Authorisation.** Guests and members are participants; the creator and agents are not
  players. The caller is always the acting subject, as for submissions
  (`submission_service.py:116-119`). Not your turn, stale version and rule violations are
  rejected before any state change.
- **Concurrency.** Writes lock the activation row and then the game row in that order, the order
  already used by submissions and proposals, so a move cannot race the end of a round. A client
  retry after a timeout returns a version conflict rather than applying twice.
- **Input validation.** Request bodies are Pydantic models with integer tile ids, bounded list
  lengths and a bounded total, and every id is checked against the caller's rack and the table.
- **Lexicon.** The pack is read-only deployment data, size bounded and validated at load; no
  user input reaches it.
- **Abuse.** A per-user rate limit on moves and draws; a classroom behind one address shares the
  edge limit of 30 requests per second (`deploy/compose/nginx/nginx.conf:46`), which a turn-based
  game stays well under.

## 9. Quality Notes

- **Existing debt** (do not imitate; see FU-n): activities routes import domain models and the
  broadcast module directly (`backend/app/api/v1/activities.py:28-58`); services construct
  concrete repositories and only a few Protocol ports exist
  (`backend/contexts/activities/application/ports.py`); `backend/CLAUDE.md` and
  `frontend/CLAUDE.md` carry stale counts and versions; `docs/traceability.csv` lacks R30.49.
- **Patterns to follow:** the proposal service for lock order, pinned participants and
  not-found hiding (`group_proposal_service.py:363-374,766-780`); the platform wakes module for
  post-commit publishing (`backend/app/wiring/platform_wakes.py`); the lazy canvas panel for a
  dedicated pane; ports for the lexicon, following `application/ports.py`.
- **Reuse inventory:** `resolve_room_access` and the room helpers
  (`backend/contexts/conversation/application/access.py:67-179`); `check_raw`
  (`backend/shared_kernel/auth/ratelimit.py`); `audit.emit` (`backend/shared_kernel/audit.py:127-171`);
  `ActivitiesFacade.open_session` for sessions; the broadcast module for events; the subject and
  round code helpers (`subject_code.py`); `wsManager`, `useToast`, `usePrefersReducedMotion`,
  `STabs`, `SDrawer` and the shared buttons on the frontend; the classroom simulator
  (`frontend/sim/README.md`) for multi-participant checks.

## 10. Risks and Rollback

- **Scale.** This is the largest activity feature so far. The milestones keep each step
  committable, and the engine is pure so most risk is testable without a database.
- **Lexicon coverage.** A valid character or word missing from the pack will be rejected and
  frustrate players. The public move log records rejected sets for the research team to review,
  and production data should be the full dictionary, not the fixture.
- **Absent players.** A rostered participant who leaves stalls their turns until the timer
  passes them, and their rack stays unplayed, so a team may not be able to win. The stall end
  condition and the deadline bound the round. Handling roster changes is FU-5.
- **Rules not yet piloted.** The concept note proposes a paper pilot before code. Building first
  is a user decision; the constraint values are configuration, so tuning after a pilot needs no
  code change.
- **Branch stacking (Q-4).** Migration `0116` chains onto `0115`, which exists only on the
  trial-fixes branch, so this work merges after it. If it must merge first, the migration chain
  has to be rebased.
- **Migration.** Additive: two nullable columns and three new tables, so old code runs on the
  new schema. The downgrade drops the tables and the columns, and loses game data only.
- **Rollback.** With no game type installed the feature is inert. The course file is installed
  only by an administrator and a project owner opt-in.

## 11. Acceptance Criteria

- [x] AC-1: The engine accepts a play that adds at least one rack tile and keeps every table
  tile, and rejects, with distinct error codes, a play that removes a table tile, uses a tile not
  in the player's rack, forms a set the lexicon does not accept, forms a set below the minimum
  size, or exceeds the dismantle limit.
- [x] AC-2: A generated deck partitions into valid sets for the configured unit and size, and the
  same seed and configuration produce the same deal.
- [x] AC-3: A draw moves the top pile tile to the rack and ends the turn; a draw on an empty pile
  is a pass; an expired turn is replaced by an automatic draw at the next request; a round ends
  when all racks are empty, at the deadline, or on the stall condition.
- [x] AC-4: `game_config` is validated at registration and edit, bumps the version, is stored in
  the revision, and is refused while a round is live; a game type is not individual, so it
  produces no all-submitted wake and no individual progress line.
- [x] AC-5: Migration `0116` upgrades and downgrades cleanly, and a database-tier test shows a
  concurrent play and draw serialise with one winner and one version conflict.
- [x] AC-6: With no lexicon configured, starting a game type fails with a clear error and other
  activities are unaffected; the fixture pack loads; a malformed pack is rejected at load.
- [x] AC-7: The state read returns the public view and only the caller's own rack; a
  non-participant and a caller in another room or project receive not found.
- [x] AC-8: A stale version returns a conflict, a move out of turn is rejected, an oversized or
  malformed body returns a validation error, and moves are rate limited.
- [x] AC-9: Scanning the room broadcasts, audit metadata, submission payloads, agent digests, the
  export and the agent state block of a seeded game finds no unplayed rack tile value.
- [x] AC-10: The update event carries only identifiers and the version; a client that missed
  events restores its view by refetching on reconnect.
- [x] AC-11: Each committed play, draw and automatic pass writes exactly one submission in the
  actor's session with the fixed payload, writes no echo message and enqueues no judge or wake,
  and the dashboard valid count increases.
- [x] AC-12: The research export is schema version 5, contains `game_summary.csv` and
  `game_moves.csv` keyed by round code and subject codes, and contains no rack data.
- [x] AC-13: For a live game the agent state block carries the game section within its bounds and
  with no rack values, and a delegated agent can start and end a game type through the existing
  tools.
- [x] AC-14: In the board, a participant can select rack tiles, form and take apart sets, submit a
  play and draw, with the keyboard, and sees the turn, the timer and mapped error messages;
  controls are disabled out of turn.
- [x] AC-15: Starting a game selects the activity tab and offers the board, which opens beside the
  feed on desktop and full screen on mobile.
- [x] AC-16: The new locale keys exist in `en` and `zh-TW`, and lint, type check, tests, build and
  the bundle budget pass.
- [ ] AC-17: Three guest participants complete a fixture game through the API in the classroom
  simulator or an end-to-end spec, and a manual run on staging with the real lexicon plays a round.
  The first half is done as a database-tier test (`TestAWholeRound` in
  `test_activity_game_routes_db.py`): three guests play a round through the routes to its end and
  every turn is one valid submission in the mover's session. The staging run is open.

## 12. Test Plan

| AC | Level and location |
|---|---|
| AC-1, AC-2, AC-3 | Unit, `backend/tests/unit/` for the game domain package, including property tests on tile conservation and generated decks |
| AC-4 | Unit for the type service and `is_individual_type`; unit for the activity-state block and the wake |
| AC-5 | Migration test and a `db`-tier test for the concurrent play and draw, as required for PostgreSQL-specific behaviour by `backend/CLAUDE.md` |
| AC-6 | Unit for the adapter and pack validation; integration for the start error |
| AC-7, AC-8 | Integration for the routes with member, guest, creator and foreign-tenant callers |
| AC-9 | Integration leak test over every serialised output of a seeded game |
| AC-10 | Unit for the broadcast payload; frontend socket test for the refetch and the reconnect resync |
| AC-11, AC-12 | Integration for the submission path and the export builder |
| AC-13 | Unit for the state block; integration with the delegated tool using a fake agent |
| AC-14, AC-15, AC-16 | Frontend component, composable and view tests; locale parity; lint, type check, build, bundle check |
| AC-17 | `frontend/sim` or Playwright with guest contexts, then a manual run through the `run` skill on staging |

## 13. SRS Delta

Applied to `REQUIREMENTS.md` on 2026-12-14, when the spec was approved.

Amend **[R30.47]** by adding `game_config` to the list of behavioural definition fields kept as
an immutable revision, and amend **[R30.44]** by adding "and, for a game type, the game section
of [R30.54]". Add the following entries after [R30.49].

- **[R30.50]** **Game activity types.** An `ActivityType` may declare `game_config`, whose presence marks it a game type and whose absence leaves every existing type unchanged. It carries the tile unit (component or character), the minimum set size, an optional limit on the sets a team may take apart in a round, a per-turn time limit and the rack size, and it is validated at registration and edit. `game_config` is a behavioural definition field under [R30.23] and [R30.47]: an edit bumps the type's version, is kept in its revision and is refused while an activation of the type is live. Unlike `validator_config` it is shown to participants, because it states the rules of play. A game type is neither individual nor group: it never triggers the all-submitted wake ([R15.28]), and the individual progress line of [R30.44] does not apply to it.
- **[R30.51]** **Game round.** A game activation runs one game for the whole room. Its roster is pinned at start as the human participants other than the room creator who are connected at that moment, at least two, and a start with fewer is refused. The platform deals each rostered participant a private rack from a deck generated so that it can be completely played, keeps the draw pile, the shared table of sets and a version counter on the server, and accepts a play or a draw only from the participant whose turn it is and against the current version. A play must add at least one tile from the player's rack, keep every tile already on the table, and leave every set valid in the lexicon ([R30.55]) and at least the configured size, within the configured limit on sets taken apart. A draw moves the top tile of the pile into the player's rack and ends the turn. Turns pass in roster order, skipping emptied racks, and a turn not completed by its deadline passes with an automatic draw, evaluated at the next request for the game. The round ends when every rack is empty, when its time limit is reached, or when the pile is empty and every participant who holds tiles has passed consecutively.
- **[R30.52]** **Private racks.** A participant's rack is readable only by that participant. It never appears in a room broadcast or echo, in an audit event, in an agent's context, in the research export, in any other participant's read or in a log, and a request for another participant's rack, or for a game the caller may not read, is answered as not found. The room creator and agents see the shared table, the pile count and each participant's rack count, never tile values. Realtime events for a game carry identifiers and the version only, and a client rebuilds its view by reading.
- **[R30.53]** **Game records.** Each committed play, draw or automatic pass writes one submission in the acting participant's session, with a fixed payload and without an echo message, judge or wake, so that attempt numbers, the dashboard counts and the activity-state block continue to work. The server also keeps an append-only public move log of the sets added and taken apart. The research export adds a per-game summary and the public move log, keyed by the round code and subject codes, and carries no rack contents ([R33.10]).
- **[R30.54]** **Game state for agents.** For a live game, the activity-state block of [R30.44] states the round status, the turn number, the participant whose turn it is by code, the pile count, the sets on the table within the block's bounds, each participant's rack count, the sets taken apart against any limit, and the time remaining. It carries no rack tile values.
- **[R30.55]** **Lexicon.** The sets accepted in a game come from a lexicon supplied at deployment as read-only data outside the repository's tracked content, in which a set of component or character tiles maps to the character or word it forms. When it is absent, game types cannot be started and the rest of the platform operates normally. Each game records the lexicon version it was played under.

## 14. Open Questions

1. Late joiners and leavers: the roster is pinned at start, so a late joiner only watches and a
   leaver's rack stays out of play. Whether to deal late joiners in, or return a leaver's tiles to
   the pile, needs a decision (FU-5).
2. Component granularity for a minimum set size of three: the existing pair table is two-part, so
   three-tile characters need decompositions flattened to a chosen depth from the IDS source, and
   the equivalence of variant forms (亻 and 人, 氵 and 水) must be settled with the research team.
3. Word-level data: the word list for three- and four-character words is not yet prepared, so
   production use of the word level depends on it; the engine and tests do not.
4. Relation to the study: whether this task replaces the CRAT task or adds to the proposal's
   component task (拆字蓋樓) is undecided, and affects naming and the future packs.
5. Licensing: the CHISE-derived data is GPLv2 and the ministry dictionaries are CC BY-ND for
   internal use. Supplying them as deployment data for research use is assumed acceptable and
   should be confirmed by the research team.
6. Defaults for `turn_seconds` and `rack_size` and the constraint values need calibration, ideally
   by a paper pilot with a single student against a group of three, as described in the concept
   note.

## 15. Deviation Log

Appended by /build. Empty means the implementation matches this spec exactly.

- D-1: The goal that decks "can always be completely played" is narrowed to what AC-2 states
  and the generator guarantees: the deck partitions into valid sets, and at least one rack can
  form a set on the first turn, so a deal is never dead. Whether a team can clear the table
  depends on which player holds which tile, which is the difficulty the study calibrates, and
  proving it needs a search over cooperative play that is a research task of its own (FU-9).
  Raised with the user when M1 was reported.
- D-2: The end reasons gain `ended` (a facilitator ending the round, or the round's type being
  removed under it), because `time_up` is wrong for a game stopped by hand and the database check
  on `end_reason` needs the value. `game_config` also gains `pile_size` (default 6, 0 to 60),
  which the design did not list but the deal needs to size the draw pile; it is stored with the
  other fields and versioned with the type.
- D-3: A rejected play is not written to the move log. The route answers with an error and the
  request's transaction rolls back, so the log holds committed turns only. The risk section's
  statement that the log records rejected sets for the research team therefore does not hold;
  the lexicon-coverage risk is instead observable through the error responses, and a durable
  record of rejected sets is FU-10.
- D-4: The lexicon directory reaches the game service through a process-wide provider that the
  `configure_game_lexicons_step` startup step configures from `SMAP_GAMES_LEXICON_DIR`, not through
  a settings read inside the context. The context may not import `app` (pinned by
  `test_activities_examples_layering`), and services are built per request, so the pack cache has to
  live in the provider that outlasts a request.

- D-5: A game type has a fixed shape, which the design left open: its payload schema is the
  fixed turn schema (`GAME_TURN_PAYLOAD_SCHEMA`), its validator is the in-process `game_turn`, and
  it declares neither creativity scoring nor `group_config`. One domain rule
  (`assert_game_type_shape`) enforces this at registration, at edit and when a course file is
  loaded, so the submission bridge can rely on the payload being valid by construction.
- D-6: A participant who submits directly to a game type is refused with a 409
  (`GameSubmissionRefused`). Turn submissions are written only by the game service, in the
  actor's session, so the board and the submission log cannot disagree.
- D-7: A read that may resolve an expired clock takes the activation lock before the game row,
  which is the order every write and `ActivationService.end` already use. Locking the game row
  first, as the design described, can deadlock against a write that holds the session row.
- D-8: The agent state block is rendered for an active activation only, bounds the table to 20
  sets and caps each face at four characters on one line, and carries counts for racks. The
  design named the bound without these numbers.
- D-9: Starting a game round runs inside a savepoint in `ActivationService.start`. A delegated
  start reports a refused game to the model and lets the turn commit, so without the savepoint
  the round survived without a game. The arq worker also configures the lexicon directory at
  startup, since the web lifespan's initializers never run there and a delegated start deals the
  game inside the worker. The compose mount is staging only, as the design said.
- D-10: Individual turns write no audit row. A play, draw or automatic pass is already a
  submission and a move-log row with its seat and clock, so the game's start and finish are the
  only game audit events, which narrows the NFR line that listed turn expiry.
- D-11: The board opens in the shared `SDrawer` at size `lg` below the desktop breakpoint, which
  the drawer renders at the full screen width on a phone, rather than as a separate full-screen
  surface. On desktop it takes the canvas's grid slot, so the board and the canvas are mutually
  exclusive: opening one closes the other, and closing the canvas this way also clears its
  remembered open state for that room.
- D-12: Only the board's width is remembered per room, never whether it was open, because a round
  may be over by the next visit. The canvas's split pane was extracted into a generic
  `useSplitPane` with a `persistOpen` option for this, and `useCanvasSplitPane` is now a wrapper
  over it with unchanged behaviour (it had no tests; `useSplitPane` has them now).
- D-13: The board's lazy chunk boundary is a `defineAsyncComponent` export in the activities slice
  index rather than a dynamic import at the chatroom host. The host already imports the slice
  index statically, so a host-side dynamic import would not have moved anything into its own
  chunk. The build confirms a separate `GameBoard` chunk of 15 KB.
- D-14: The board is keyed by the activation id, not by what is known of the activation's type,
  and closes only once the type is known not to be a game. A room that joined late may not have
  the type yet while the panel is already fetching it, and gating on the type would have opened
  the board with no round.

- D-15: The packs the shipped course names are built by a converter, `python -m smap.lexicon`,
  which the design left as an operations step without naming a tool. It reads the research team's
  derived tables, which stay outside the repository, and writes the two pack files; the command
  is described in `docs/operations.md` section 7b.4. Three choices in it need the research team's
  confirmation. Only the groups typed as the same component in another glyph form are equivalent
  tiles, because the expert-annotation column of the variant table is empty and look-alike groups
  would make wrong sets valid. The ear radical sits in two groups (邑 and 阜), which the lexicon
  refuses because a tile can be in one class only, so the converter joins them and says so. The
  word pack takes two-character, non-proper, common-character words at a frequency of at least
  1e-6 from the word-frequency table, which is a provisional stand-in for a familiarity measure,
  and the sensitive-word lists come in as files rather than being kept in the repository. With the
  real tables this gives 3,903 components in 25 equivalence groups and 6,096 words once the team's
  sensitive-word lists are applied.
- D-16: The final audits of the whole task diff found no Critical or High finding. Four things
  were fixed: the "a game cannot also declare group_config" rule moved into the shared shape gate
  so an edit that omits `game_config` cannot skip it; the game query is keyed by the round, so a
  finished round no longer stands in for the next one in the same room; the three game routes send
  `Cache-Control: private, no-store` because each answer holds the caller's rack; and a deeply
  nested pack is reported as an invalid pack instead of a 500.
- D-17: A greedy simulation on the real packs (each player adds one set from their own rack, or
  draws; no rearranging) deals and plays through 2 to 6 seats in under 25 ms per deal, and ends
  stalled in every one of 240 games, with a median of 10 to 38 tiles left. This says only that the deal and
  the engine work at production size and that clearing the table needs the rearranging and the
  discussion the study is after; it is not a measure of winnability (FU-9).
- D-18: The first CI run of the branch failed on things the work reached through the branch rather
  than through this feature, and they were fixed on it: the traceability index lacked the new
  requirements, a CRAT test helper had a wrong return type and format, `openapi.json` had gained a
  byte order mark that the CI exporter does not write, dnspython in the lock had a published fix
  (2.9.2), and four orjson advisories with no fix were handled by moving the log writer to the
  standard json module and ignoring them with reasons (FU-16).

## 16. Follow-ups

- FU-1: a wake trigger for a stuck team, with a per-game claim and a counts-only notice.
- FU-2: Rummy teacher and analyst agent packs and their tests.
- FU-3: the extensible set levels (shared-component groups and word chains).
- FU-4: drag and drop on the board.
- FU-5: roster changes after start.
- FU-6: `docs/traceability.csv` had no row for R30.49. Done: the index was regenerated for R30.49 to R30.55
  when CI's repo gate failed on it.
- FU-7: stale counts and versions in `backend/CLAUDE.md` and `frontend/CLAUDE.md`.
- FU-8: a game view on the teacher dashboard.
- FU-9: a solver that decides whether a deal is winnable by a team, and a measure of how many
  deals are, to calibrate rack size, pile size and the constraints without a paper pilot for every setting.
- FU-10: a durable record of rejected plays (set, error code, seat), written outside the rolled-back
  request, so the research team can review lexicon gaps as the risk section intended.
- FU-11: erasing a participant deletes their hand row (the hands table cascades from sessions), so
  the seat numbers of a live or finished game shift: racks are saved to the wrong row and the export
  names the wrong subject. A game must keep the seat and tombstone the person, which touches the
  repository, the view, the room state, the export and the API schema; until then a hard delete of
  a user who sat in a game is unsafe.
- FU-12: a cold pack loads inside `play` while the activation and game locks are held, and the pack
  cache is unbounded. The real packs parse in about 45 ms, so this matters only for a pack near the
  32 MiB cap; warm the provider before locking or load single-flight, and cache the deal's index per
  pack, if packs grow.
- FU-13: quality notes from the final audit that do not change behaviour: the directory provider is a
  filesystem adapter in `application/`; `_record_turns` returns silently when the type is missing;
  `StoredMove`, `list_moves`, `GameService.view`, `playable_entries`, `partition_exists`, `canSubmit`
  and two frontend types are reachable only from tests; `rules` crosses the view as a bare dict;
  `record_game_turn` repeats the insert sequence of `_record`; `activation_service` imports the game
  service inside a function on a wrong reason; `useGameState` and `GameBoard` are large; the
  facade grows to 76 methods and `ChatroomView` to 2,191 lines; the expiry timer can re-arm after
  unmount; the three new tables sit after `__all__`. `partition_exists` is exponential on a real pack
  and is a test oracle only.
- FU-14: security hardening from the final audit: strip `game_config` tuning from the type list for
  members who are not the project owner; check the seat before taking the row locks so an unseated
  member cannot queue behind them; carry the game id in a move so a stale tab from the previous round
  cannot send tile ids at the next one; state in the route that reading may commit.
- FU-15: `test_activity_type_revisions_db.py` depends on the order in which validators register, so
  it fails in some orderings of a full database-tier run; it predates this task and CI's single
  process run hides it.
- FU-16: four orjson advisories (PYSEC-2026-4403 to 4406) have no fixed release, including 3.13.0, and
  are ignored in both dependency-audit steps with the reasoning in `ci.yml`. Remove the ignores when
  orjson ships a fix. The log writer no longer uses orjson, which closes the one path that serialized
  user-influenced text.
