"""`python -m smap.lexicon <components|words>`: build a lexicon pack from the research tables.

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

from contexts.activities.domain.game.config import LEXICON_KEY
from contexts.activities.infrastructure.lexicon_pack import parse_lexicon_pack

from . import build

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
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{key}.json"
    fd, tmp = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(pack, ensure_ascii=False, separators=(",", ":")))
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


if __name__ == "__main__":
    app()
