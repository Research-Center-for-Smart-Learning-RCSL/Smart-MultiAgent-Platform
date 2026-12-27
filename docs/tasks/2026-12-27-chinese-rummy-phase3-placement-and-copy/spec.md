---
type: feature
status: implemented
created: 2026-12-27
requirements: [R30.50, R30.51, R30.53, R30.54, R30.55, R30.56, R30.57]
depends_on: []
---

# Chinese Rummy phase 3: placement-aware component sets and copyable tiles

## 1. Summary

Two requests followed the phase 2 staging runs. First, players discuss moves in the chat, and many
components (糹, 亻, 扌, 灬) are hard to type, so discussion stalls on input. Every tile on the board
gains a copy button that puts its face on the clipboard. Second, a component set is accepted today
whatever order and shape its tiles are in, so 刀 and 口 form both 召 and 叨, and 口 and 八 form both
只 and 叭. A component set now carries a structure, left-right or top-bottom, and an order, and it is
valid only when both match the character, for game types that turn this on. The board lets a player
switch a staged set between the two structures, shows the set in that shape, and reorders its tiles.
The players are the three students of a classroom group; the research team reads the records.

## 2. Goals and Non-goals

**Goals**
- Any tile a reader can see on the board can be copied to the clipboard with one click, by players
  in and out of turn and by spectators.
- In a game type with placement on, a component set is valid only when its structure and its tile
  order match a lexicon entry; a set whose tiles form a character in another placement is refused
  and penalised like any invalid set, and the research record tells the two apart.
- The component lexicon carries each character's structure, read from the research pair table.
- The board shows component sets in their structure, lets the player on turn switch it and reorder
  the tiles, and the agent block and the research export state the structure.
- Placement is a per-type setting; types and games that do not turn it on behave exactly as today.

**Non-goals**
- Structures beyond left-right and top-bottom (enclosures, three-part rows). The pair table has
  none: its 3,903 characters are 2,831 ⿰ and 1,072 ⿱ (Q-9).
- Sets of three or more components and their nested structure. They belong to phase 2 Part B, which
  is blocked on research data and must specify nested structure when it is built (FU-1).
- Any placement rule at the word level, which is already order-sensitive and has no structure.
- Inserting a tile into the chat composer, or a component palette beside it (Q-1).
- Telling a player that a refused set had the right components in the wrong place (Q-7).
- Changing how sets taken apart are counted (Q-8).
- Changing the deal solver's search; deal sets are re-verified against the new pack, not redesigned.

## 3. Clarifications

| ID | Question | Decision | Rationale |
|---|---|---|---|
| Q-1 | How do players get a component into the chat? | Click to copy it to the clipboard, then paste. | Chosen over a component palette beside the composer and over inserting a clicked tile into the composer. The user's choice; it is the smallest change and works the same in every view. |
| Q-2 | How fine is the placement rule? | Tile order and structure (left-right or top-bottom). | Chosen over order only (leaves 只/叭, 吧/邑, 暈/暉, 冑/胄, 土/士, 棗/棘 ambiguous) and over order only with those characters removed. Order alone separates 22 pairs in the shipped pack; structure separates the remaining 6. |
| Q-3 | Spec first or build directly? | Spec first, then build. | Placement changes the rules, the lexicon format, the records and the deal sets. |
| Q-4 | Own-rack tiles select on click; how are they copied? | A small copy button beside every tile, everywhere tiles are shown. | Chosen over listing the viewer's own tiles in the players list (copy from there) and over a copy-mode switch. The user preferred copying from anywhere, including the rack and the table on the player's own turn, over fewer buttons. |
| Q-5 | How does a player set a set's structure? | A left-right / top-bottom switch on each staged component set; the tiles are laid out in that shape; arrows reorder them. A new set starts left-right. | Chosen over a label-only switch with tiles always in a row. The shape on screen is the shape of the character, which is the point of the rule. Left-right is the default because 2,831 of 3,903 characters use it. |
| Q-6 | Is placement always on or a type setting? | A game type setting, on by default for new component types; a game keeps the setting it started with. | Lets the research team compare conditions. A stored type without the key keeps today's behaviour, so nothing changes until a type is edited. |
| Q-7 | What happens to a set with the right components in the wrong place? | Refused and penalised exactly like an invalid set, with the same message; the attempt record carries a distinct code. | Chosen over a message naming the placement as wrong (a hint) and over no penalty with a retry (trial and error finds the placement). |
| Q-8 | Does reordering or restructuring a committed set count as taking it apart? | No. A set keeps its identity by its tiles, as today; the result must still be valid. | Keeps the dismantle rule and the deal solver's multiset model unchanged. Turning 召 into 叨 on the table becomes a legal, uncounted move. Decided in analysis, not asked. |
| Q-9 | Where does structure data come from? | The `結構` and IDS columns of the research pair table, which the converter already reads but discards. | The table covers every character of the shipped pack and lists component A as left or top and B as right or bottom. CJKVI IDS parsing stays with Part B. |

## 4. Current State

**Lexicon.** A pack is JSON with `format: 1`, `version`, `equivalents`, `component` and `character`
(`backend/contexts/activities/infrastructure/lexicon_pack.py:35-42`); an entry is `{text, parts}`
(`lexicon_pack.py:28-32`) and the domain `LexiconEntry` holds only `text` and `parts`
(`backend/contexts/activities/domain/game/lexicon.py:19-24`). The lookup key maps parts through the
equivalence groups and sorts them for the component unit, keeping order for the character unit
(`lexicon.py:80-82`); `forms()` returns every text under a key (`lexicon.py:74-75, 84-92`).
Equivalents map each member to the first of its group (`lexicon.py:95-105`).

**Pack production.** `python -m smap.lexicon components` reads the research pair table
(`backend/smap/lexicon/__main__.py:91-107`). The table's columns are 答案字, 結構, 部件A(左或上),
部件B(右或下), IDS(台灣字形優先) and 筆畫數 (fixture header at
`backend/tests/unit/test_lexicon_convert.py:24`). `build.component_entries` keeps only the text and
the two components, as `parts=[A, B]` (`backend/smap/lexicon/build.py:15-17, 50-58`), so the shipped
parts are already in reading order and `結構` and the IDS are dropped. The version is
`"<kind>-<sha12>"` of the content (`build.py:143-160`). The local research table
(`_projects_documents/題庫草稿/T3/exhaustive/pair_table.csv`, untracked) has 3,903 rows, every one
either ⿰/左右 (2,831) or ⿱/上下 (1,072), with the IDS operator agreeing with `結構` on every row.

**What order-blind matching accepts.** In the shipped pack, 22 component pairs share their parts
and differ only in order (召/叨, 加/另, 忘/忙, 帕/帛, 則/負, 吟/含, 售/唯, 啻/啼 and 14 more), and 6
share order and differ only in structure (只/叭, 吧/邑, 暈/暉, 冑/胄, 土/士, 棗/棘). Today `forms()`
returns both members of each pair for either arrangement.

**Engine.** `canonical_set` sorts the tile ids of a component set (`engine.py:47-53`) and
`_read_proposal` applies it to every proposed set (`engine.py:242`). `_check_set` raises
`SetTooSmall`, `SetTooLarge`, then `InvalidSet` when `forms()` is empty (`engine.py:252-258`), all
in `PENALISED_RULE_ERRORS` (`engine.py:154-159`, errors at `errors.py:64-79`), which the service
records as an attempt and turns into a penalty draw (`game_service.py:259-273`). Sets taken apart
are counted by set equality between canonical old and new tables (`engine.py:113-118`), and the
docstring states reordering a component set is not a dismantle (`engine.py:50-52`). A set is a bare
`tuple[int, ...]` (`model.py:92, 124-125`).

**Storage and API.** Tables, moves and attempts are JSONB: `activity_games.table_sets`
(`backend/contexts/activities/infrastructure/tables.py:423`), `activity_game_moves.added`/`removed`
(`tables.py:469-470`), `activity_game_attempts.proposed` and `code` (`tables.py:491-492`). The
committed table and the move log are stored canonical, refused attempts and staging raw in client
order (`game_repo.py:133, 224, 262-263, 298`; `game_service.py:304-311`). `PlayIn` is
`{base_version, table: list[list[int]]}` (`backend/app/api/v1/activity_games.py:72, 76-82`);
`GameRulesOut` carries unit, min set size, the two dismantle limits and turn seconds
(`activity_games.py:115-123`); `GameStateOut.table_forms` runs parallel to `table`, and each move's
`SetOut` carries `forms`. The view computes forms on the stored order (`game_view.py:150-156, 218,
228-229`).

**Type configuration.** `GameConfig` holds unit, min set size, the dismantle limits, turn seconds,
rack and pile sizes, lexicon, deal set and deal (`backend/contexts/activities/domain/game/config.py:38-58`);
keys added in phase 2 are omitted from the stored form while unset (`config.py:60-66`). Deal sets
are pinned to the lexicon version and the rules (`deals.py:89-116`), so a new pack version refuses
existing deal sets until they are re-verified.

**Solver and deck.** The solver indexes every entry by its sorted canonical parts, because a perfect
team lays tiles in a valid order (`solver.py:65-74`); racks and tables are multisets
(`solver.py:101, 222, 232`). The deck helpers match on `Counter`s (`deck.py:35-91`).
`playable_entries` is used only by tests (`domain/game/__init__.py:4`).

**Agents and research.** The agent activity block prints table sets joined by `+` in stored order
(`backend/contexts/activities/application/activity_context_provider.py:516-554`, fed from
`facade.py:636-653`). The research export writes `added_sets`/`removed_sets` canonical and
`proposed_sets` raw, with no forms (`backend/contexts/conversation/application/research_export_builder.py:597-651, 862-863`).
The Rummy agent pack describes word order but nothing about component placement
(`backend/contexts/agents/infrastructure/examples/packs/chinese-rummy-room.json:47, 72, 99`).

**Board.** The tile is `GameTileButton.vue`, a `button.game-tile` with `aria-pressed`, an
`aria-label` of 「牌 {face}」 and the face `aria-hidden` (`frontend/src/slices/activities/components/GameTileButton.vue:12-28`).
It appears in the rack and the loose area (`GameBoard.vue:452-471, 487-501`) and in the player's own
editable staged sets (`GameSetRow.vue:75-117`). Everywhere else tiles are plain spans: other seats'
hands (`GameBoard.vue:320-330`), read-only sets (`GameSetRow.vue:119-125`), others' staging
(`GameBoard.vue:422-449`). The reorder arrows exist only at the word level
(`GameBoard.vue:397`; `GameSetRow.vue:82-116`), and `setKey` sorts component sets for change and
dismantle detection (`gameStaging.ts:140-168`; `GameBoard.vue:151-158`). `toProposal` and the
staging upload keep set order (`gameStaging.ts:195-197`; `useGameState.ts:381, 410-421`). The
viewer's own seat in the players list shows only a count (`GameBoard.vue:321`).

**Clipboard.** `useClipboard` (`frontend/src/shared/composables/useClipboard.ts:38-53`) returns
whether a write succeeded; `SCopyField.vue:26-31, 54-64` is the reference use with
`toast.error(t('common.copyFailed'))`; `useToast` is at `shared/composables/useToast.ts:20-39`.

**Requirements.** R30.50 lists the `game_config` fields (`REQUIREMENTS.md:2357`), R30.55 says a set
maps to the character or word it forms and says nothing of order or structure (`REQUIREMENTS.md:2362`),
and R30.56 allows reordering at the word level only (`REQUIREMENTS.md:2363`).

## 5. Design

### Options considered

**Representation of structure in the API. Option A, parallel arrays**: `table_structures` beside
`table` and `table_forms`, `structures` beside `table` in `PlayIn` and the staging request, and
`structure` on `SetOut`. No existing field changes shape and the frontend already reads
`table_forms` this way. **Option B, set objects**: every set becomes `{tiles, structure}`. Cleaner
type, but every reader and the generated client change at once, and an old client would break.

**Storage. Option A, embed per set in the JSONB**: a placed component set is stored as
`{"tiles": [...], "structure": "lr" | "tb"}`, a set without structure stays a list. No migration;
one repository helper reads both shapes. **Option B, parallel JSONB columns** on games, moves and
attempts. Typed per column, but three migrations and parallel lists that can drift.

**Matching. Option A, a second lexicon index** keyed by structure and ordered canonical parts,
consulted when placement is on. **Option B, one ordered index** and sorting at the call site when
placement is off. Option B moves the order-blind rule out of the lexicon into each caller.

### Decision

API Option A, storage Option A, matching Option A.

The lexicon pack moves to `format: 2`, in which a component entry may carry `"structure": "lr"` or
`"tb"`; `format: 1` packs still load, with no structure. `PackLexicon` keeps its existing
order-blind index and adds a placed index keyed by `(structure, ordered canonical parts)`, and
`forms()` gains an optional structure argument that selects it. The converter writes the structure
from `結構` and checks it against the IDS operator, failing on a disagreement.

`GameConfig` gains `placement: bool`, valid only for the component unit, stored only when true, so
every stored config stays canonical and means "off". The type form defaults it to on for a new
component type. A game reads the setting from its own config snapshot, so a game started before an
edit keeps its rule. Starting a game with placement on is refused when the pack has a component
entry without structure, with a new `activities/game-lexicon-unplaced` problem, in the same place a
missing lexicon refuses a start.

With placement on, a set is a sequence of tile ids plus a structure. `canonical_set` keeps the
order and `_read_proposal` pairs each set with its structure; a component set of exactly two tiles
must have one, a larger set has none and can only fail until Part B. `_check_set` asks `forms()`
with the structure; when that is empty but the order-blind index has a form, it raises
`MisplacedSet`, a subclass of `InvalidSet` with its own `code`, so the penalty path is unchanged.
The service records the subclass's code on the attempt and answers the client with `InvalidSet`'s
problem, so the screen cannot tell the two apart (Q-7). Dismantle counting compares sets by their
sorted tiles, as today (Q-8). The committed table and the move log store placed order and
structure; forms in the view use them.

The deal solver keeps its multiset model: a perfect team can always choose a valid order and
structure, so a deal's verdict does not change. Rules gain `placement`, so deal sets are verified
under rules that include it, and they must be re-verified against the new pack version, which the
version pin already enforces (§10).

On the board, every rendered tile gets a sibling copy button (Q-4), not a nested one, with its own
label, enabled in and out of turn. A staged component set in a placement game shows a two-option
switch, left-right and top-bottom, lays its tiles out side by side or stacked, and shows arrows in
the matching direction; committed and read-only sets use the same layout. `setKey` keeps sorting for
dismantle detection and adds order and structure for change detection.

Given up: a hint when only the placement is wrong, enclosure structures, three-part structures, and
a nicer response type for the generated client.

## 6. Detailed Changes

- **Backend, lexicon** (`contexts/activities`): `Structure` enum (`lr`, `tb`) in the game domain;
  `LexiconEntry.structure: Structure | None`; `lexicon_pack.py` accepts `format` 1 or 2, `structure`
  only on component entries of a format 2 pack; `PackLexicon` builds the placed index and exposes
  `forms(unit, values, structure=None)` and `has_structure()`. `smap/lexicon/build.py` writes
  `structure` from `結構` (左右 → `lr`, 上下 → `tb`) and checks the IDS operator; the pack format
  becomes 2.
- **Backend, rules and engine**: `GameConfig.placement` and `Rules.placement`, validated against the
  unit; `canonical_set`, `_read_proposal`, `_check_set` and the dismantle comparison as in §5;
  `MisplacedSet(InvalidSet)` in `errors.py` with code `activities/game-set-misplaced`, added to
  `PENALISED_RULE_ERRORS` through its parent; start check for an unplaced pack in `game_service.py`.
- **Backend, storage**: one helper in the game repository that writes and reads a set in either
  shape, used for `table_sets`, `added`, `removed` and `proposed`. Migration required: no.
- **Backend, agents and research**: the activity block prints a placed set as its tiles in order
  with the structure named, for example `刀+口（上下）`; the research export writes placed sets in
  IDS form (`⿱刀口`) in `added_sets`, `removed_sets` and `proposed_sets`, and the attempts file
  carries `activities/game-set-misplaced`. The Rummy pack's teacher, peer and analyst prompts state
  the placement rule and the switch.
- **API contract**: `GameRulesOut.placement: bool`; `PlayIn.structures` and the staging request's
  `structures` (optional, parallel to `table`/`sets`, each `"lr" | "tb" | null`);
  `GameStateOut.table_structures`, staging `structures`, and `SetOut.structure`. `game_config` gains
  `placement`. `gen:api` rerun required: yes.
- **Frontend** (`slices/activities`): `GameTileCopy.vue`, a small icon button
  (`DocumentDuplicateIcon`) using `useClipboard` and `useToast`, beside every tile in
  `GameTileButton` hosts and plain tiles (rack, loose, staged sets, read-only sets, other seats'
  hands, others' staging); `gameStaging.ts` carries a structure per set, `newSet` starts `lr`,
  `setStructure(index, s)` added, `setKey` split into a dismantle key (sorted) and a change key
  (order and structure); `GameSetRow.vue` takes a `structure` and a `placement` prop, lays tiles out
  in a row or a column, shows the switch when editable and arrows in the matching direction;
  `toProposal` and the staging upload send `structures`; the rules line adds the placement rule
  when on; `ActivityTypeForm.vue` gains the placement toggle for the component unit. New keys under
  `activities.game`: `copyTile` (「複製「{face}」」), `copiedTile`, `structure`,
  `structureLeftRight`, `structureTopBottom`, `moveUp`, `moveDown`, `rulesPlacement`, and the form's
  `placement` label and hint, in both locales.
- **Deploy/config**: regenerate `components.json` with the new converter and re-verify the deal
  sets under the new version and rules before switching a type's placement on (§10). No env var or
  compose change.

## 7. NFR Checklist

- [ ] i18n: every new label, toast and rules line through `$t()`; `i18n.game.test.ts` parity holds
  (no `|` or `@` in the switch labels).
- [ ] Audit log: N/A. Turns stay unaudited (first dossier D-10); a type edit that sets `placement`
  is already a versioned definition change under R30.50.
- [ ] Tenant isolation: no new endpoint; the play and staging routes keep their room authorisation
  (`activity_games.py:290-302`).
- [ ] Error handling UX: a refused placement shows the existing invalid-set message; a start refused
  for an unplaced pack names the cause to the room creator; a failed copy shows
  `common.copyFailed`.
- [ ] Performance: the placed index doubles a small in-memory map (3,903 entries); one copy button
  per tile adds at most about 60 buttons to the board.

## 8. Security Considerations

The change touches user input processing (the play and staging bodies) and an agent prompt surface.
`structures` is validated at the API boundary as a list no longer than the table, of `lr`, `tb` or
null, and a structure on a set that cannot take one is refused before the engine. The agent block
prints only structure names the platform writes. The clipboard write sends only a tile face the
reader can already see, and nothing reaches the clipboard without a click. No auth, key or tenant
surface changes.

## 9. Quality Notes

- **Existing debt**: the activities application layer imports infrastructure types (phase 2 FU-1);
  do not add to it, keep the set (de)serialization inside the repository. The equivalence group
  that merges 邑/阝/阜 (`build.py:86-107`) is now position-aware by construction (阝 on the left of
  可 forms 阿, on the right of 召 forms 邵); revisit its docstring, not the rule.
- **Patterns to follow**: parallel arrays exactly like `table_forms`; error classes with a `code`
  as in `errors.py`; config keys omitted while unset as in `config.py:60-66`; focus handling after a
  move as in `GameSetRow.vue:46-57`; a sibling button inside `game-set__slot` as the move arrows do.
- **Reuse inventory**: `useClipboard`, `useToast`, `SCopyField.vue` (pattern), the shared
  `common.copyFailed` key, `moveWithinSet`, `GameSetRow`'s arrows and focus fallback,
  `lexicon.canonical()`, the converter's CSV reader, the deal `verify` CLI
  (`smap/lexicon/deals.py:39-113`).

## 10. Risks and Rollback

- **Deal sets go stale.** A new pack version refuses every existing deal set (`deals.py:89-116`).
  The rollout regenerates the pack, re-verifies the deal sets under the new version and rules, and
  only then edits a type to turn placement on. A type left off keeps the old pack version until its
  deal set is re-verified; the regenerated pack is a separate file name so both can be deployed.
- **Old games.** A game started before the deploy has list-shaped sets and no `placement` in its
  config, so it plays and reads as today.
- **Harder play.** Placement removes 28 ambiguous acceptances and asks for a structure choice; the
  rule line and the teacher prompt say so. The research team can compare with placement off.
- **Rollback.** Code rollback is safe while no placed game exists. After one has been played, an
  older build would read object-shaped sets as invalid; turn placement off and let placed games end
  before rolling back, or keep the repository helper in a hotfix.

## 11. Acceptance Criteria

- [x] AC-1: The converter writes a `format: 2` component pack whose every entry has `structure`
  from `結構`, and fails when `結構` and the IDS operator disagree; a `format: 1` pack still loads.
- [x] AC-2: With placement on, 刀 then 口 in top-bottom forms 召 and not 叨, 口 then 刀 in
  left-right forms 叨 and not 召, and 口 then 八 forms 只 in top-bottom and 叭 in left-right; with
  placement off every arrangement forms what it forms today.
- [x] AC-3: With placement on, a set whose tiles form a character only in another order or
  structure is refused, costs the turn and a penalty draw, returns the same problem as an invalid
  set, and is recorded with `activities/game-set-misplaced`.
- [x] AC-4: With placement on, the committed table, the move log and the view keep each set's order
  and structure, and `table_forms` matches them; a game started without placement reads and plays
  as before.
- [x] AC-5: Reordering or restructuring a committed set does not count as taking it apart; the
  result is still checked.
- [x] AC-6: `game_config.placement` is accepted only for the component unit, is absent from the
  stored config when false, is on by default in the new-type form, appears in `GameRulesOut` and the
  rules line, and a start with placement on and a pack lacking structure is refused with
  `activities/game-lexicon-unplaced`.
- [x] AC-7: On the board of a placement game, a staged component set shows a left-right/top-bottom
  switch, lays its tiles out in that shape, starts left-right, and reorders with arrows in the
  matching direction; committed, read-only and others' staging sets show the same shape; the play
  and staging requests carry the structures.
- [x] AC-8: Every tile on the board (rack, loose, staged, committed, other seats' hands, others'
  staging) has a copy button, enabled for players in and out of turn and for spectators; a click
  writes the face to the clipboard and shows a toast, and a failed write shows `common.copyFailed`.
- [x] AC-9: The agent activity block names each placed set's structure, the research export writes
  placed sets in IDS form, and the Rummy agent pack states the placement rule.
- [x] AC-10: On staging, with the regenerated pack and re-verified deals, a scripted run shows 召
  accepted only in its placement, a misplaced set refused and penalised, a structure switch
  reflected on another player's board, and a copied tile pasted into the chat.

## 12. Test Plan

- AC-1: unit, `test_lexicon_convert.py` (fixture rows for 左右, 上下 and a disagreeing IDS) and
  `lexicon_pack` parsing tests for formats 1 and 2.
- AC-2, AC-3, AC-5: unit, `test_rummy_engine.py` and `test_rummy_deck.py` with a fixture pack holding
  召/叨 and 只/叭 with structures; the existing order-blind tests stay for placement off.
- AC-4: unit, `test_game_service.py` for storage round trips of both shapes; db tier,
  `test_activity_game_routes_db.py` for a placed play and a legacy game.
- AC-6: unit, `GameConfig` validation and canonical form; route test for the refused start;
  component test for the type form default.
- AC-7, AC-8: component, `GameBoard.test.ts`, `gameStaging.test.ts`, `useGameState.test.ts`, a new
  `GameTileCopy.test.ts` with the clipboard mocked; the out-of-turn and others'-staging assertions
  are updated to exclude copy buttons, not weakened.
- AC-9: unit, `activity_context_provider` and research export tests; pack content test in
  `test_agent_example_packs.py`.
- AC-10: manual on staging through a Playwright script like the phase 2 showcase run.

## 13. SRS Delta

Amend **[R30.50]**: after "the rack size," insert "for the component unit, whether sets are judged
on placement,".

Amend **[R30.55]**: append "For the component unit a lexicon may also record each character's
structure, left-right or top-bottom, with its components in reading order. In a game whose type
judges placement, a component set forms a character only when its components are in that order and
it has that structure; a set whose components form a character only in another placement is refused
like any invalid set, and the attempt is recorded as misplaced. A game that judges placement cannot
start with a lexicon that lacks structure."

Amend **[R30.56]**: replace "At the word level a player can reorder the characters of a set they are
staging." with "At the word level a player can reorder the characters of a set they are staging. In a
game that judges placement, a player can set a staged component set to left-right or top-bottom and
reorder its components, and every component set is shown in its structure. Every tile on the board
can be copied to the clipboard by any reader."

Amend **[R30.54]**: append "A set of a game that judges placement is shown with its structure."

## 14. Open Questions

1. Whether the research team wants the IDS form or two separate columns (components, structure) in
   the export; the IDS form is the default here.
2. Whether the copy button should also copy a whole set as one string; not requested.

## 15. Deviation Log

- **D-1, two pairs stay ambiguous under placement.** Section 4 lists six pairs that share an order
  and differ only by structure. Building the real pack shows that four of them do differ (只/叭,
  吧/邑, 暈/暉, 棗/棘), but 土/士 is 十 over 一 in both, and 冑/胄 reach the same parts through the
  variant equivalence. Placement cannot tell these apart, so both forms are accepted for them, as
  they are today. Distinguishing them would need stroke-length data the lexicon does not hold.
- **D-2, the deal solver and `DealRules` carry no placement.** A deal is verified as solvable without
  placement. Placement never makes a deal unsolvable, because a perfect team picks the order and
  structure each character needs; it only removes wrong arrangements. Verdicts are therefore the
  same, and the lexicon version pin already forces every deal to be re-verified against the new
  pack.
- **D-3, structure inputs are lists that default to empty.** `PlayIn.structures` and
  `StagingIn.structures` are non-optional lists with an empty default, and the route reads an empty
  list as omitted. The OpenAPI generator renders an optional list as a field that can only be null,
  which would have made the generated client unable to send it.
- **D-4, the type form switch appears only when editing a component game.** Section 6 assumed the
  activity type form edits `game_config`; it does not, and game types are installed from a course,
  not built in the form. The form therefore shows the placement switch only when editing an
  existing component game, and sends the stored game config back with that one setting changed.
  "On by default for new component types" is met by the shipped Chinese Rummy course, whose
  component type now sets `placement: true`. Stored types keep their setting until edited, as Q-6
  intended.
- **D-5, placement tests live in their own file.** Section 12 names `test_rummy_engine.py`; the
  placement cases are in `test_rummy_placement.py` with their own fixture tiles, and the storage
  round trips are in `test_game_set_storage.py`, so the existing order-blind tests stay unchanged.
- **D-6, the AC-10 run used the characters the fixed deal holds.** Deal `components-3p-0` has no 刀,
  so 召 cannot be built from it. The staging run of 2026-12-27 (three guests, room
  `11a07f84-34db-4868-9b84-77331cd84f10`) showed the same rule with the deal's own tiles: 糹 then 召
  stacked was refused, penalised and recorded as `activities/game-set-misplaced`, and the same tiles
  side by side were accepted as 紹; 艹 then 因 and 木 then 火 stacked were accepted as 茵 and 杰.
  Another player's board showed the stacked arrangement while it was staged, and a tile copied from
  another seat's hand was pasted into the chat. The rebuilt pack has the same 3,903 entries as the
  one it replaced, and regenerating the deal set with the original parameters gave the same ten
  deals, racks and piles, now pinned to `components-1a0fe1ad91fb`; `deals verify` passed for all ten.

## 16. Follow-ups

- **FU-1, Part B must carry nested structure.** Phase 2 Part B (three to six components from CJKVI
  IDS) must define how a placed set of more than two components is structured and chosen on the
  board, building on the `structure` field introduced here.
- **FU-2, the game application layer imports infrastructure classes.** `game_service.py` and
  `game_view.py` import `GameStagingStore`, `StoredStaging`, `GameRepository`, `StoredGame` and
  `StoredMove` directly (pre-existing, found by the phase 3 quality audit). This change only added a
  `structures` field to those records. Protocols and application-owned records would restore the
  dependency direction.
