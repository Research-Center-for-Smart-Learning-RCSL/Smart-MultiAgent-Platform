---
type: feature
status: implemented
created: 2026-12-29
requirements: [R15.28, R30.50]
depends_on: []
---

# Chinese Rummy: wake the teacher agent when a game ends by play

## 1. Summary

A Chinese Rummy round ends its game when every rack is empty or when the game stalls (the
pile is empty and a full cycle of turns placed nothing), but the activation behind it keeps
running until its time limit. The teacher agent was woken only by that time limit, so in a
staging run on 2026-12-29 (room `00177e48`) the game stalled at 03:22 and the teacher agent
wrapped up at 03:41, leaving three players with nineteen minutes of silence. The teacher
agent's prompt already tells it to review the game and end the activation once the
activity state shows the game over; it was simply never woken at that moment. This change
adds a platform wake, claimed once per activation, at the moment a game ends by play.

## 2. Goals and Non-goals

Goals: when the game of an active game activation ends because every rack is empty or
because it stalled, each binding whose activity grant allowlists the type is woken once,
explicitly, with a platform notice naming the activity and how the game ended.

Non-goals: the platform does not end the activation itself; the teacher agent decides, as
its prompt already directs. A game that ends because the time limit passed is left to the
existing deadline wake, which fires for the same moment. No prompt, schema or frontend
change.

## 3. Clarifications

- Q-1: Should the teacher agent wrap up as soon as the game ends, rather than at the time
  limit? Answer (user, 2026-12-29): yes, "改成牌局一結束 TA 就收尾".
- Q-2: Wake the teacher agent, or end the activation from the platform? Decided in
  implementation: wake. The deadline wake already works this way, the teacher agent's
  prompt step 4 already covers the case, and the teacher agent may still choose to start
  the second game type afterwards, which an automatic end would pre-empt.

## 4. Current State

A game finishes in `GameService._persist`
(`backend/contexts/activities/application/game_service.py:501`), which audits
`activity.game_finished` and wakes nobody. Every committed move is followed by
`dispatch_game_turn` (`backend/app/wiring/platform_wakes.py`), from the play, draw and read
routes (`backend/app/api/v1/activity_games.py`) and, through the `check_game_turn` job,
from the game tools and the peer-approved move. A game type never claims the all-submitted
wake (`is_individual_type`, `backend/contexts/activities/domain/group_consent.py:93`), so
its activation's `completion_notified_at` column is never written.

## 5. Design

`dispatch_game_turn` already runs after every commit that can end a game. When it finds no
agent turn due, it now calls `dispatch_game_end`, which reads the stored game through
`ActivitiesFacade.claim_game_end`. A finished game whose end reason is all racks empty or
stalled is claimed through the existing guarded UPDATE on `completion_notified_at`,
audited as `activity.game_end_notified`, and the granted bindings are woken with the new
platform trigger `game_end`. Reusing the column needs no migration, and the guarded UPDATE
makes the claim once per activation however many callers race to it.

## 6. Detailed Changes

- `platform_events.py`: `game_end_notice` and `PlatformActivityEvents.claim_game_end`.
- `facade.py`: `ActivitiesFacade.claim_game_end`, from the stored view.
- `activation_repo.py`: docstring of `claim_completion` names its second use.
- `platform_wakes.py`: `TRIGGER_GAME_END`, `dispatch_game_end`, called from
  `dispatch_game_turn` when no agent turn is due.
- `orchestration/domain/models.py`: `game_end` joins `PLATFORM_TRIGGERS`, so it bypasses
  autostop and is not counted.
- `turn_engine.py`: `_WAKE_REASONS["game_end"]`.

## 7. NFR Checklist

One extra stored-game read after a move that leaves no agent turn due, the same read
`game_turn_due` already makes; the claim itself runs only once a game has finished.

## 8. Security Considerations

The notice is built from the activity name, which `_quoted_name` reduces to one line, and
a fixed phrase per end reason; no participant text reaches it. The wake goes only to
bindings whose activity grant allowlists the type, as the other activity wakes do.

## 9. Quality Notes

Follows the shape of `dispatch_all_submitted` (claim, commit, then enqueue post-commit,
best-effort with a logged failure).

## 10. Risks and Rollback

If the teacher agent does not end the activation on this wake, the deadline wake still
fires at the time limit, as before. Rollback is a revert; no data migration.

## 11. Acceptance Criteria

- [x] AC-1: A game that ends with every rack empty, or stalled, in an active activation is
  claimed once and wakes the granted bindings with trigger `game_end` and a notice naming
  the activity and the end reason.
- [x] AC-2: A game that ended because time ran out, or because the activation was ended,
  claims nothing; nor does an ended, foreign or already-claimed activation, or a type that
  is not a game.
- [x] AC-3: Every move that leaves no agent turn due checks for the game end.
- [x] AC-4: `game_end` is a platform trigger and has a wake reason.
- [x] AC-5: On staging, a three-player game that stalls is wrapped up by the teacher agent
  within a minute, and the activation ends.

## 12. Test Plan

AC-1 to AC-4: `backend/tests/unit/test_game_end_wake.py`, mutation-checked. AC-5: the
three-guest driver on staging.

## 13. SRS Delta

[R15.28], appended: "When the game of an active game activation ends because every rack
is empty or because it stalled, the platform wakes those bindings once per activation with
a platform notice stating only the activity name and how the game ended; this wake is
explicit on the same terms and does not end the activation. A game that ends because the
activation's time limit passed is covered by the deadline wake."

## 14. Open Questions

None.

## 15. Deviation Log

- D-1: `backend/tests/unit/test_class_start_trigger.py` pins the exact set of platform
  triggers; it gained `game_end`, as it gained `game_turn` in phase 4. `docs/traceability.csv`
  was regenerated for the extended [R15.28].

## 16. Follow-ups

None.

## 17. Verification Record

AC-1 to AC-4: `test_game_end_wake.py`, mutation-checked (dropping the end check from
`dispatch_game_turn`, the end-reason filter, the game-type check, or `game_end` from the
platform triggers each fails a test); backend unit suite 13558 passed; CI green on PR #357.
AC-5: deployed to staging at `59f0fa80` on 2026-12-29 and run with three scripted guests in
room `00177e48`. The teacher agent started the word game; the game stalled at 05:44:14,
audited as `activity.game_finished` and `activity.game_end_notified` with end reason
`stalled` in the same second; the worker ran one `game_end` wake; the teacher agent ended
the activation at 05:44:16 and posted its review at 05:44:18. Before the change the same
room waited from 03:22 to 03:41 for the deadline wake.
