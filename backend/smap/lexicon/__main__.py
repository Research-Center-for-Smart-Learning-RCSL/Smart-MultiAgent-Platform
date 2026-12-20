"""`python -m smap.lexicon <components|words|deals>`: lexicon packs and the deals dealt from them.

The packs are written to a directory the deployment mounts read-only; nothing here
touches the database or the running application.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

import typer

from contexts.activities.domain.game import PackLexicon
from contexts.activities.domain.game.config import (
    LEXICON_KEY,
    MAX_DISMANTLES_CEILING,
    PILE_SIZE_RANGE,
    RACK_SIZE_RANGE,
)
from contexts.activities.domain.game.deals import DealSpec, parse_deal_set
from contexts.activities.domain.game.errors import DealSetInvalid, DealUnavailable, LexiconInvalid
from contexts.activities.domain.game.model import MIN_SET_SIZE_RANGE, TileUnit
from contexts.activities.domain.game.solver import SolveResult
from contexts.activities.infrastructure.deal_set_file import deal_set_path, load_deal_set
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack, parse_lexicon_pack

from . import build, deals

app = typer.Typer(
    help="Build Chinese Rummy lexicon packs from the research team's derived tables.",
    no_args_is_help=True,
)

_OutDir = Annotated[
    Path, typer.Option("--out-dir", help="Directory the deployment mounts as the lexicon directory.")
]
_Key = Annotated[str, typer.Option("--key", help="Pack key, the `lexicon` value of a game type.")]


@app.callback()
def _main() -> None:
    """Keep the group form so `python -m smap.lexicon words` stays the invocation."""


def _rows(path: Path, delimiter: str) -> Iterator[dict[str, str]]:
    # QUOTE_NONE: dictionary glosses carry stray quotation marks that are not CSV quoting.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle, delimiter=delimiter, quoting=csv.QUOTE_NONE)


def _lines(path: Path | None) -> set[str]:
    if path is None:
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()}


def _write(out_dir: Path, key: str, pack: dict[str, object]) -> Path:
    if not LEXICON_KEY.fullmatch(key):
        raise typer.BadParameter(
            "a key is 1 to 64 letters, digits, hyphens or underscores", param_hint="--key"
        )
    # The server's own reader decides what a valid pack is, so a pack that passes here
    # loads there. Writing through a temporary name and renaming keeps a running game
    # from ever reading half a file (docs/operations.md 7b.3).
    parse_lexicon_pack(pack)
    return _write_json(out_dir / f"{key}.json", pack)


def _write_json(target: Path, data: dict[str, object]) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        # mkstemp makes the file owner-only, and the container that reads the mount runs
        # as another user. A pack is not secret (docs/operations.md 7b.4).
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


@app.command("components")
def components_cmd(
    pair_table: Annotated[Path, typer.Option("--pair-table", exists=True, dir_okay=False)],
    variants: Annotated[Path, typer.Option("--variants", exists=True, dir_okay=False)],
    out_dir: _OutDir,
    key: _Key = "components",
) -> None:
    """Characters made of two components, with the glyph variants treated as one component."""
    entries = build.component_entries(_rows(pair_table, ","))
    named = build.named_groups(_rows(variants, ","))
    groups = build.merge_overlapping(named)
    pack = build.make_pack("components", component=entries, equivalents=groups)
    target = _write(out_dir, key, pack)
    typer.echo(f"{target.name}: {len(entries)} characters, {len(groups)} groups, version {pack['version']}")
    for group in groups:
        if sum(1 for n in named if set(n) <= set(group)) > 1:
            typer.echo(f"note: overlapping groups were joined: {'/'.join(group)}")


@app.command("words")
def words_cmd(
    dictionary: Annotated[
        Path, typer.Option("--dictionary", exists=True, dir_okay=False, help="concised.tsv")
    ],
    frequency: Annotated[
        Path, typer.Option("--frequency", exists=True, dir_okay=False, help="token<TAB>freq table")
    ],
    common_chars: Annotated[
        Path, typer.Option("--common-chars", exists=True, dir_okay=False, help="common_chars.tsv")
    ],
    out_dir: _OutDir,
    key: _Key = "words",
    min_frequency: Annotated[float, typer.Option("--min-frequency")] = build.DEFAULT_MIN_FREQUENCY,
    exclude_words: Annotated[
        Path | None, typer.Option("--exclude-words", exists=True, dir_okay=False)
    ] = None,
    exclude_chars: Annotated[
        Path | None, typer.Option("--exclude-chars", exists=True, dir_okay=False)
    ] = None,
) -> None:
    """Familiar two-character words, one entry per word."""
    freq = {row["token"]: float(row["freq"]) for row in _rows(frequency, "\t")}
    common = build.common_characters(_rows(common_chars, "\t"))
    entries = build.word_entries(
        _rows(dictionary, "\t"),
        freq,
        common,
        min_frequency=min_frequency,
        exclude_words=_lines(exclude_words),
        exclude_chars="".join(_lines(exclude_chars)),
    )
    pack = build.make_pack("words", character=entries)
    target = _write(out_dir, key, pack)
    typer.echo(f"{target.name}: {len(entries)} words, version {pack['version']}")


deals_app = typer.Typer(help="Fixed deals: generate them with the solver, or check a set again.")
app.add_typer(deals_app, name="deals")

_LexiconDir = Annotated[
    Path,
    typer.Option("--lexicon-dir", exists=True, file_okay=False, help="The deployment's lexicon directory."),
]


@deals_app.command("generate")
def deals_generate_cmd(
    lexicon_dir: _LexiconDir,
    lexicon: Annotated[str, typer.Option("--lexicon", help="Pack key the deals are dealt from.")],
    key: Annotated[str, typer.Option("--key", help="Deal set key, the `deal_set` value of a game type.")],
    unit: Annotated[str, typer.Option("--unit", help="component or character")] = "component",
    min_set_size: Annotated[
        int, typer.Option("--min-set-size", min=MIN_SET_SIZE_RANGE[0], max=MIN_SET_SIZE_RANGE[1])
    ] = 2,
    per_turn: Annotated[
        int, typer.Option("--max-dismantles-per-turn", min=1, max=MAX_DISMANTLES_CEILING)
    ] = 2,
    seats: Annotated[int, typer.Option("--seats", min=2, max=6)] = 3,
    rack_size: Annotated[
        int, typer.Option("--rack-size", min=RACK_SIZE_RANGE[0], max=RACK_SIZE_RANGE[1])
    ] = 8,
    pile_size: Annotated[
        int, typer.Option("--pile-size", min=PILE_SIZE_RANGE[0], max=PILE_SIZE_RANGE[1])
    ] = 6,
    count: Annotated[int, typer.Option("--count", min=1, max=1000, help="Deals to keep.")] = 20,
    tries: Annotated[int, typer.Option("--tries", min=1, help="Candidates to try at most.")] = 200,
    first_seed: Annotated[int, typer.Option("--first-seed", min=0)] = 0,
    budget: Annotated[int, typer.Option("--budget", min=1, help="Solver nodes per verdict.")] = 200_000,
    replace: Annotated[
        bool, typer.Option("--replace", help="Overwrite an existing deal set of this key.")
    ] = False,
) -> None:
    """Keep deals a team can win and cannot win without taking sets apart."""
    target = deal_set_path(lexicon_dir, _checked_key(key))
    if target.exists() and not replace:
        # Types name deals by id, and an id does not pin its racks: regenerating a set
        # silently changes what groups already assigned to it will play.
        typer.echo(f"{target} exists; pass --replace to overwrite it", err=True)
        raise typer.Exit(code=1)
    if unit not in {u.value for u in TileUnit}:
        raise typer.BadParameter("component or character", param_hint="--unit")
    prefix = f"{key[:40]}-{seats}p-"
    if len(f"{prefix}{first_seed + tries - 1}") > 64:
        raise typer.BadParameter("the deal ids would pass 64 characters", param_hint="--first-seed")
    pack = _pack(lexicon_dir, lexicon)
    rules = deals.rules_for(unit, min_set_size, per_turn)
    kept: list[DealSpec] = []
    tally: dict[str, int] = {}
    for candidate in deals.candidates(
        pack,
        rules,
        seats=seats,
        rack_size=rack_size,
        pile_size=pile_size,
        first_seed=first_seed,
        tries=tries,
        budget=budget,
        id_for=lambda seed: f"{prefix}{seed}",
    ):
        verdict = f"{candidate.with_rearranging.value}/{candidate.without_rearranging.value}"
        tally[verdict] = tally.get(verdict, 0) + 1
        if candidate.spec is not None:
            kept.append(candidate.spec)
            typer.echo(f"kept {candidate.spec.id} ({candidate.spec.verification['nodes']} nodes)")
            if len(kept) >= count:
                break
    typer.echo(
        "verdicts (with/without taking sets apart): "
        + ", ".join(f"{k} {v}" for k, v in sorted(tally.items()))
    )
    if not kept:
        typer.echo("no deal was kept; nothing written", err=True)
        raise typer.Exit(code=1)
    deal_set = deals.make_deal_set(lexicon, pack, rules, kept)
    _write_deal_set(lexicon_dir, key, deals.to_json(deal_set))
    typer.echo(f"{target}: {len(kept)} deals, version {deal_set.version}")


@deals_app.command("verify")
def deals_verify_cmd(
    lexicon_dir: _LexiconDir,
    key: Annotated[str, typer.Option("--key", help="Deal set key.")],
    budget: Annotated[int, typer.Option("--budget", min=1)] = 200_000,
) -> None:
    """Check a deal set against the pack now on disk and solve every deal again."""
    try:
        deal_set = load_deal_set(lexicon_dir, _checked_key(key))
    except (DealUnavailable, DealSetInvalid) as exc:
        typer.echo(f"deal set {key}: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    pack = _pack(lexicon_dir, deal_set.lexicon)
    failed = 0
    if pack.version != deal_set.lexicon_version:
        typer.echo(
            f"pack {deal_set.lexicon} is {pack.version}, the set was made for {deal_set.lexicon_version}"
        )
        failed += 1
    for spec in deal_set.deals:
        with_, without, _ = deals.judge(
            pack, deal_set.rules, [list(r) for r in spec.racks], list(spec.pile), budget=budget
        )
        ok = with_ is SolveResult.WINNABLE and without is SolveResult.NOT_WINNABLE
        failed += not ok
        typer.echo(f"{'ok  ' if ok else 'FAIL'} {spec.id}: {with_.value}/{without.value}")
    if failed:
        raise typer.Exit(code=1)


def _checked_key(key: str) -> str:
    if not LEXICON_KEY.fullmatch(key):
        raise typer.BadParameter(
            "a key is 1 to 64 letters, digits, hyphens or underscores", param_hint="--key"
        )
    return key


def _pack(lexicon_dir: Path, key: str) -> PackLexicon:
    try:
        return load_lexicon_pack(lexicon_dir, _checked_key(key))
    except LexiconInvalid as exc:
        typer.echo(f"lexicon {key}: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _write_deal_set(lexicon_dir: Path, key: str, data: dict[str, object]) -> Path:
    # The server's own reader decides what a valid set is, as for packs.
    parse_deal_set(data)
    return _write_json(deal_set_path(lexicon_dir, _checked_key(key)), data)


if __name__ == "__main__":
    app()
