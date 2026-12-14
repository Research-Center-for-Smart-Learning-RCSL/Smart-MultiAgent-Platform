# Chinese Rummy: a cooperative tile task over components, characters and words

Status: concept, not yet a task dossier
Date: 2026-12-07
Scope: a candidate replacement for, or addition to, the CRAT word-puzzle task in the NSTC
undergraduate study, aimed at tasks in which discussion arises because the task needs
it. Which of the two it becomes is undecided. This note
records the reasoning, worked examples and open questions. It does not change code. A
playable illustration of the examples was published as an artifact titled "中文拉密範例".

Evidence markers used below: **[V]** checked in this repository or by a script run during
this session; **[S]** taken from a web search result summary whose page was not opened;
**[M]** stated from memory of the literature and not verified.

Cross-references:
- `nstc-undergrad-proposal-fit-assessment.md` (the proposal this task serves)
- `../tasks/2026-11-10-crat-lab-trial-fixes/spec.md` (the CRAT trial this note follows)

## 1. Problem

The research lead's working note of 2026-12-07 frames the question as which classroom
tasks make students discuss and which teacher guidance helps that discussion. The
proposal's own research questions are narrower in this respect: a read of the proposal
PDF (`_projects_documents/大專生國科會計畫.pdf`, not tracked in this repository) reports
that RQ1 to RQ4 concern the scoring logic of the design and teacher agents, the analyst's
reports, teacher utility, and pre and post creativity with discussion output [S]. The
proposal's three tasks are the word puzzle (CRAT), a component-building task (拆字蓋樓)
and an object reinterpretation task (萬物新解) [S], so a component-level Rummy overlaps the
construct of the second task rather than the first. In the lab trials of the CRAT room, the task was solvable by one
student, so discussion did not occur because nothing required it, and facilitation
quality was therefore not the binding constraint.

The structural reason is that a CRAT item has one answer that any member can verify at
once. Group research calls such tasks intellective or disjunctive (Steiner's task
typology, Laughlin's "truth wins" scheme) [M]: the group result equals the result of its
best member, and the others only confirm it. Raising difficulty does not change this, it
only lowers the chance that someone finds the answer.

Earlier remedies were set aside after discussion with the research lead. Splitting the
clue so that each student sees one part was judged artificial, because it manufactures a
need for information exchange that the task does not have. Character-coining,
reinterpretation and riddle-design tasks were rejected for scoring and execution
difficulty, for being unnatural, and for being infeasible respectively. What remains is
a requirement for a task that makes talk useful without a manufactured rule, ties to
Chinese character structure, and can be scored without human raters. The research lead
proposed a Chinese adaptation of Rummikub (拉密), with a draw pile, and asked that the
tiles need not be limited to components but may also be characters and words.

## 2. Concept

In Rummikub, players hold private racks of tiles, build valid sets on a shared table, and
draw a tile from a pile when they cannot play. On a turn they may rearrange any set
already on the table, provided every set is valid when the turn ends. The player who
empties the rack wins [M]. The adaptation keeps those mechanics and changes two things:
the tiles are Chinese language units, and the players are one team whose goal is to
empty all racks together.

Drawing is the part of the game that makes the rearrangement rule matter. A drawn tile
that fits nowhere forces the team to take apart a set that was already valid and rebuild
it, which is the behaviour of interest. The pile order is random in play and fixed in the
worked examples so that the answers can be checked.

The same rules can be applied at four levels, listed with the Rummikub idea each
corresponds to. The research lead chose the first two levels for the study, and the last
two are kept as later extensions.

- Components to characters. A tile is a component (部件, for example 木, 日, 亻, 氵), and a
  set is a real character made of two tiles.
- Characters to words. A tile is a character, and a set is a real two-character word
  read in the order the tiles are placed.
- Shared-component groups, the analogue of a Rummikub group. A tile is a character, and a
  set is three or more characters that share one first-level component, for example 晴,
  暗, 時 and 明 sharing 日. A character that contains two components, such as 明 (日 and
  月), behaves like a flexible tile that can join either group.
- Word chains, the analogue of a Rummikub run. A tile is a word, and a set is three or
  more words in which each word starts with the last character of the previous one, for
  example 明天, 天空, 空氣.

## 3. Why it may serve the study

Flexibility. Using a drawn tile frequently requires splitting a finished set back into
its parts. Insight research calls this chunk decomposition, one of the two main routes by
which a solver changes a problem's representation, and the research group around Luo
uses Chinese characters as its material [S]. Tightly bound chunks are harder to split
than loosely bound ones, and later work argues that decomposition and reorganization are
separate processes [S]. The link to the study's construct is plausible but unproven
here, and transfer from a game to general creativity is not established [M].

Discussion. The task is additive rather than disjunctive. Many partial finds add up to
the result, no one can verify that a given arrangement is optimal, each tile can be used
once so allocation must be agreed, and different members tend to see different splits of
the same tiles. These are conditions under which exchanging partial ideas is useful
without an imposed rule. This is an argument, not a finding. A set being checkable
against a dictionary still lets one strong member work alone, and a pilot is needed to
learn whether talk actually occurs.

Rack design is the main lever on that outcome. With a private rack for each student,
which is the original structure of the game, each member holds tiles the others cannot
see, so reaching a team goal requires saying what one holds and planning together. With
one shared rack, play is faster but one member can direct the rest, which the
cooperative-game literature calls the alpha player problem [M]. A private rack per
student with a small tile count is the proposed default, on the grounds that it is the
game's own structure and not an added rule. The research lead chose this design on
2026-12-07. It must still be weighed against the slower turn rhythm of a chat room, and
how turns are arranged there remains open.

Difficulty. The task must be hard enough that one student cannot clear a rack alone in
the time allowed while a small team can, since otherwise the disjunctive problem of
section 1 returns. This can be calibrated directly by giving the same pool to a single
student and to a group of three in a pilot, and a clear advantage for the group is the
operational sign that talk has value. Difficulty should come from structure and not from
vocabulary, because rare characters or words measure what a student knows and not how
flexibly the student restructures, and they treat students unequally. Considered
constraints were a minimum set size of three tiles (the original Rummikub rule), a time
limit, a limit on how many sets may be taken apart per round, an opening threshold on
the stroke total (the analogue of the original thirty-point opening), a larger pool with
more decoys, a theme restriction on each round, and limits on what players may say. The
research lead chose the first three for the pilot. The opening threshold is deferred
because it needs a stroke table, and limits on communication are not proposed because
they are artificial rules that would suppress the interaction being measured. The
worked examples in section 4 use two-tile sets and are therefore the easy variant: with
a three-tile minimum, characters such as 森, 品, 晶 or 想 and words of three or four
characters replace them, and these have not been enumerated.

Scoring. Every quantity can be computed from a dictionary, a word list, a component
decomposition table and a frequency table, so no model judge or human rater is needed for
the primary measures (section 5).

## 4. Worked examples

All partition counts below were enumerated by a throwaway script against hand-assembled
sample dictionaries (twelve component pairs and thirty-one two-character words) **[V]**,
and the playable artifact's logic was re-checked against the same brute-force
enumeration. The dictionaries are design aids, not authoritative sources. A real
validator will accept more sets than the samples do, so the counts below hold only within
the samples and a production pool must be generated and verified from complete data.

**Components to characters.** Rack: 木, 木, 日, 月, 亻, 女, 子, 口. Pile: 目, 氵. The rack
has exactly three complete arrangements, each using every tile to make four characters:
休, 杏, 好, 明 (杏 and 呆 use the same two tiles in opposite vertical order, so the same
tiles give two characters); 休, 李, 如, 明; and 仔, 林, 如, 明. There are two deliberate
decoys. The salient pairs 好, 林 and 明 can be built together but leave 亻 and 口 with no
partner, so the team must give up 好 or 林 to finish. Separately, 杳 (木日) is valid but
uses the only 日, and 月 pairs with nothing except 日, so 杳 can never be part of a
complete arrangement. After the two pile tiles are drawn, which cannot form a character
with each other, the ten tiles have two complete arrangements: 仔, 如, 明, 沐 (氵木),
相 (木目), and 仔, 杏, 汝 (氵女), 明, 相. Starting from 仔, 林, 如, 明 only 林 must be
broken, and starting from either other arrangement two characters must be broken. The
choice made before the draw therefore has a measurable cost afterwards.

**Characters to words.** Rack: 光, 明, 天, 空, 學, 校, 生, 長. Pile: 出, 大. The rack has two
complete arrangements: 光明, 天空, 學校, 生長, and 光明, 天空, 學生, 校長. The decoy is
明天, a common word that strands 光 and 空. After the draw, which cannot form a word with
itself, the ten tiles have two complete arrangements, 光明, 出生, 大學, 天空, 校長 and
光明, 出生, 天空, 學校, 長大, and from either rack arrangement at least one word must be
broken.

**Shared-component groups.** Tiles: 晴, 暗, 時, 明, 朋, 期, 朗. Using first-level
components, 晴, 暗 and 時 contain 日, and 朋, 期 and 朗 contain 月, while 明 contains
both. There are two complete arrangements, with 明 placed in either group.

**Word chains.** Tiles: 明天, 天空, 空氣, 氣球, 球場, 場地. There are two complete
arrangements, one six-word chain and two three-word chains (明天, 天空, 空氣 and 氣球,
球場, 場地).

## 5. Measures

All measures below are computable automatically and are exportable per round, which fits
the per-puzzle separation already provided by the round code in the research export.

- Fluency: the number of valid sets on the table at the end of the round, and the number
  of distinct valid sets proposed during it.
- Completion: whether every rack was emptied.
- Flexibility: the number of distinct complete arrangements found when the team is asked
  to find another after the first, the number of previously valid sets taken apart after
  a draw, and the number of distinct structure or word types used.
- Originality: the rarity of the characters or words used, from a frequency table,
  computed within the class or against a reference list.
- Interaction, kept separate from performance: the share of messages between students,
  and the number of students who placed at least one set in a round.

A limitation is that the task is combinatorial, so it measures fluency and flexibility
well and originality only through rarity. It does not capture the novel-and-appropriate
sense of creativity.

## 6. Prior art

No cooperative, rearrangement-based Rummikub variant for Chinese language units was found
in a search of Chinese and English sources, and no research linking such a game to
flexibility was found [S]. Nearby work exists. A school-made 部首拉密 uses 104 cards with a
radical on one color and a component on another, and a player lays a card that completes
a character; it is a card-matching game and does not allow rearranging the table [S].
Other component games include the board game 動文字 reported in the press, a NTNU
component board game for primary students (Chinese Character Monsters), the Han
Characters radical-building game, a component-awareness research game named Zen Hanzi,
and printed component spelling card sets [S]. Searches of this kind are not exhaustive,
and the claim is limited to what these queries returned.

## 7. Fit with the platform

The following are hypotheses to be checked when a task dossier is written. A round brief
is plain text of at most 200 characters, enough to carry a small tile pool **[V]**
(`../tasks/2026-11-10-crat-lab-trial-fixes/spec.md`, section on the round brief), but a
draw pile and per-student racks need per-participant state that a single shared brief
does not provide. Group submission, scoring fields and pluggable validators already exist
(`nstc-undergrad-proposal-fit-assessment.md`). A turn-based game with a shared table,
private racks, a draw pile and rearrangement is a new kind of activity and is much larger
than a form-based task type. A reduced form is a round-based task in which the team
submits its sets for a fixed pool and a second submission follows a scripted draw. Which
of these to build is a decision for the task dossier, and a paper pilot should come
first.

Data needs are a component decomposition table (ideographic description sequences or an
equivalent), a word list, and character and word frequency tables, with licences to be
checked before any inclusion. Tiles should be printed in the form in which they appear
inside characters (亻, 氵) and not in their stand-alone forms; whether 人 and 亻 are the
same tile is a design decision to settle.

## 8. Open questions and proposed next step

Whether students discuss at all in the cooperative form is the main open question and
cannot be settled by reasoning. The proposed next step is a paper pilot with printed
cards, private racks and a real draw pile in a small group, before any code, to observe
talk, difficulty and pool size. Decided on 2026-12-07: each student holds a private rack,
and the study begins with the component and word levels. Decided on 2026-12-14: the pilot
uses a three-tile minimum per set, a time limit and a limit on sets taken apart per
round, added or removed one at a time to see which constraints increase talk. Other open
questions are the
acceptable tile count and difficulty for the target age group, whether a valid but
unfamiliar character or word should score, how turns are arranged in a chat room, and
which dictionary, word list and frequency sources to adopt.

## Sources

Search-result summaries, pages not opened:

- Radical Rummikub, a school-made card game: https://www.smartorange.com.tw/chineselearning/%E8%AA%9E%E6%96%87%E9%81%8A%E6%88%B2%E7%B3%BB%E5%88%97%E4%BA%8C-%E9%83%A8%E9%A6%96%E6%8B%89%E5%AF%86-%E8%AA%9E%E6%96%87%E9%81%8A%E6%88%B2%E5%B8%B6%E5%85%A5%E5%AD%B8%E7%BF%92%EF%BC%8C%E5%AD%B8%E7%BF%92/
- Han Characters: https://www.thegamecrafter.com/games/han-characters
- Zen Hanzi: https://people.csail.mit.edu/dkao/pdf/fdg2022zen.pdf
- Component-based educational board game (NTNU): https://scholar.lib.ntnu.edu.tw/en/publications/applying-component-based-strategy-to-design-an-educational-board--2/
- News report on a component board game: https://www.cna.com.tw/culture/article/20250407w005
- Chunk decomposition and reorganization, 2017: https://www.frontiersin.org/articles/10.3389/fpsyg.2017.02001/full
- Chinese character transformation task and chunk decomposition, 2015: https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2015.01025/full
- Required and optional information exchange (Doughty and Pica): https://mdsoar.org/handle/11603/21463
