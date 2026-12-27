"""The converter from the research tables to a Chinese Rummy lexicon pack (spec M6).

The tables are small inline copies of the real ones, with the real headers. What is
asserted is which rows survive and that the pack the converter writes is one the
server's own reader loads and the deck generator can deal from.
"""

from __future__ import annotations

import os
from collections.abc import Collection
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexts.activities.domain.game.deck import generate_deal, partition_exists
from contexts.activities.domain.game.errors import LexiconInvalid
from contexts.activities.domain.game.model import Rules, Structure, TileUnit
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack, parse_lexicon_pack
from smap.lexicon import build
from smap.lexicon.__main__ import app

PAIR_HEADER = "答案字,結構,部件A(左或上),部件B(右或下),IDS(台灣字形優先),筆畫數\n"
VARIANT_HEADER = "組別類型,組名,部件,Unicode,Unicode名稱,可組常用字數,例字,專家標註:是否視為同一部件\n"
DICT_HEADER = "word\tnchar\tpoly_order\tzhuyin\tvariant_type\tvariant_zhuyin\tpoly_ref\tgloss_head\n"
COMMON_HEADER = "char\tlevel\tcns_code\n"
FREQ_HEADER = "token\tfreq\n"


def _pair(text: str, a: str, b: str, structure: str = "左右", ids: str | None = None) -> dict[str, str]:
    operator = "⿰" if structure == "左右" else "⿱"
    return {
        build.PAIR_TEXT: text,
        build.PAIR_PART_A: a,
        build.PAIR_PART_B: b,
        build.PAIR_STRUCTURE: structure,
        build.PAIR_IDS: ids if ids is not None else f"{operator}{a}{b}",
    }


def _variant(kind: str, group: str, part: str) -> dict[str, str]:
    return {build.VARIANT_TYPE: kind, build.VARIANT_GROUP: group, build.VARIANT_PART: part}


def _word(word: str, *, nchar: str = "2", variant: str = "", gloss: str = "") -> dict[str, str]:
    return {"word": word, "nchar": nchar, "variant_type": variant, "gloss_head": gloss}


COMMON = set("光明天空學校生日大小白雲氣球場地")
# 光燄 is frequent enough, so only its uncommon character can be what drops it.
FREQ = {"光明": 1e-4, "天空": 1e-4, "學校": 1e-4, "光燄": 1e-4}


class TestComponentEntries:
    def test_one_entry_per_character_in_a_stable_order(self) -> None:
        rows = [_pair("林", "木", "木"), _pair("休", "亻", "木"), _pair("休", "亻", "木")]

        assert build.component_entries(rows) == [
            {"text": "休", "parts": ["亻", "木"], "structure": "lr"},
            {"text": "林", "parts": ["木", "木"], "structure": "lr"},
        ]

    def test_each_entry_keeps_the_table_order_and_names_its_structure(self) -> None:
        rows = [_pair("召", "刀", "口", "上下"), _pair("叨", "口", "刀")]

        assert build.component_entries(rows) == [
            {"text": "叨", "parts": ["口", "刀"], "structure": "lr"},
            {"text": "召", "parts": ["刀", "口"], "structure": "tb"},
        ]

    def test_a_structure_the_ids_contradicts_is_refused(self) -> None:
        with pytest.raises(build.ConversionError, match="召"):
            build.component_entries([_pair("召", "刀", "口", "上下", ids="⿰刀口")])

    def test_a_structure_other_than_left_right_or_top_bottom_is_refused(self) -> None:
        with pytest.raises(build.ConversionError, match="包圍"):
            build.component_entries([_pair("回", "囗", "口", "包圍", ids="⿴囗口")])

    def test_a_character_listed_twice_with_different_parts_is_refused(self) -> None:
        with pytest.raises(build.ConversionError, match="休"):
            build.component_entries([_pair("休", "亻", "木"), _pair("休", "人", "木")])

    def test_a_row_without_both_parts_is_skipped(self) -> None:
        assert build.component_entries([_pair("不", "一", ""), _pair("之", "", "丶")]) == []

    def test_a_table_without_the_expected_column_is_refused_by_name(self) -> None:
        with pytest.raises(build.ConversionError, match="部件A"):
            build.component_entries([{build.PAIR_TEXT: "休"}])


class TestEquivalentGroups:
    def test_only_glyph_variants_of_one_component_are_equivalent(self) -> None:
        rows = [
            _variant("同一性變體", "人/亻", "人"),
            _variant("同一性變體", "人/亻", "亻"),
            _variant("形近易混", "己/已/巳", "己"),
            _variant("形近易混", "己/已/巳", "已"),
        ]

        assert build.equivalent_groups(rows) == [["人", "亻"]]

    def test_a_group_of_one_has_nothing_to_be_equivalent_to(self) -> None:
        assert build.equivalent_groups([_variant("同一性變體", "月", "月")]) == []

    def test_the_types_can_be_named_on_purpose(self) -> None:
        rows = [_variant("形近易混", "己/已", "己"), _variant("形近易混", "己/已", "已")]

        assert build.equivalent_groups(rows, types={"形近易混"}) == [["己", "已"]]


class TestOverlappingGroups:
    def test_groups_that_share_a_glyph_become_one_class(self) -> None:
        rows = [
            _variant("同一性變體", "邑/阝", "邑"),
            _variant("同一性變體", "邑/阝", "阝"),
            _variant("同一性變體", "阜/阝", "阜"),
            _variant("同一性變體", "阜/阝", "阝"),
            _variant("同一性變體", "人/亻", "人"),
            _variant("同一性變體", "人/亻", "亻"),
        ]

        groups = build.equivalent_groups(rows)

        assert groups == [["人", "亻"], ["邑", "阝", "阜"]]
        assert len({tile for group in groups for tile in group}) == sum(len(g) for g in groups)

    def test_the_server_accepts_what_the_converter_produces_for_a_shared_glyph(self) -> None:
        rows = [
            _variant("同一性變體", "邑/阝", "邑"),
            _variant("同一性變體", "邑/阝", "阝"),
            _variant("同一性變體", "阜/阝", "阜"),
            _variant("同一性變體", "阜/阝", "阝"),
        ]
        pack = build.make_pack(
            "components",
            component=[{"text": "阿", "parts": ["阝", "可"]}],
            equivalents=build.equivalent_groups(rows),
        )

        lexicon = parse_lexicon_pack(pack)

        assert lexicon.forms(TileUnit.COMPONENT, ["阜", "可"]) == ("阿",)


class TestWordEntries:
    def _words(
        self,
        rows: list[dict[str, str]],
        *,
        min_frequency: float = build.DEFAULT_MIN_FREQUENCY,
        exclude_words: Collection[str] = frozenset(),
        exclude_chars: str = "",
    ) -> list[str]:
        entries = build.word_entries(
            rows,
            FREQ,
            COMMON,
            min_frequency=min_frequency,
            exclude_words=exclude_words,
            exclude_chars=exclude_chars,
        )
        return [str(entry["text"]) for entry in entries]

    def test_keeps_a_familiar_two_character_word(self) -> None:
        assert self._words([_word("光明")]) == ["光明"]

    def test_drops_words_of_another_length(self) -> None:
        assert self._words([_word("光", nchar="1"), _word("光明天", nchar="3")]) == []

    def test_drops_proper_nouns_by_their_gloss(self) -> None:
        assert self._words([_word("光明", gloss="地名。在某處。")]) == []
        assert self._words([_word("光明", gloss="1.人名。")]) == []

    def test_drops_a_spelling_variant_entry(self) -> None:
        assert self._words([_word("光明", variant="變")]) == []

    def test_drops_a_word_with_an_uncommon_character(self) -> None:
        assert self._words([_word("光燄")]) == []

    def test_a_word_exactly_at_the_frequency_floor_stays_and_one_below_goes(self) -> None:
        assert self._words([_word("光明")], min_frequency=1e-4) == ["光明"]
        assert self._words([_word("光明")], min_frequency=1.01e-4) == []

    def test_a_word_with_no_frequency_is_below_any_positive_floor(self) -> None:
        assert self._words([_word("大小")]) == []

    def test_drops_what_the_team_excludes_by_word_or_by_character(self) -> None:
        rows = [_word("光明"), _word("天空"), _word("學校")]

        assert self._words(rows, exclude_words={"天空"}) == ["光明", "學校"]
        assert self._words(rows, exclude_chars="校") == ["光明", "天空"]

    def test_is_sorted_and_free_of_duplicates(self) -> None:
        rows = [_word("學校"), _word("光明"), _word("光明")]

        assert self._words(rows) == ["光明", "學校"]


class TestPackVersion:
    def test_the_same_content_is_the_same_version(self) -> None:
        a = build.make_pack("words", character=[{"text": "光明"}])
        b = build.make_pack("words", character=[{"text": "光明"}])

        assert a["version"] == b["version"]

    def test_different_content_is_a_different_version(self) -> None:
        a = build.make_pack("words", character=[{"text": "光明"}])
        b = build.make_pack("words", character=[{"text": "光明"}, {"text": "天空"}])

        assert a["version"] != b["version"]

    def test_the_equivalents_are_part_of_what_the_version_names(self) -> None:
        entries = [{"text": "休", "parts": ["亻", "木"]}]
        a = build.make_pack("components", component=entries)
        b = build.make_pack("components", component=entries, equivalents=[["人", "亻"]])

        assert a["version"] != b["version"]


# ---- the command line, end to end ---------------------------------------------------

runner = CliRunner()

WORDS = [
    "光明",
    "天空",
    "學校",
    "大小",
    "白雲",
    "氣球",
    "生日",
    "場地",
    "地球",
    "日光",
    "校長",
    "大地",
    "明天",
    "天氣",
    "空氣",
    "學生",
    "大學",
    "小學",
    "生氣",
    "空白",
]
WORD_CHARS = sorted({c for w in WORDS for c in w})


def _write_words_inputs(tmp: Path) -> dict[str, Path]:
    dictionary = tmp / "concised.tsv"
    dictionary.write_text(
        DICT_HEADER + "".join(f"{w}\t2\t0\tx\t\t\t\t普通詞\n" for w in WORDS),
        encoding="utf-8",
    )
    common = tmp / "common.tsv"
    common.write_text(COMMON_HEADER + "".join(f"{c}\t常用\t1\n" for c in WORD_CHARS), encoding="utf-8")
    freq = tmp / "freq.tsv"
    freq.write_text(FREQ_HEADER + "".join(f"{w}\t1.0e-04\n" for w in WORDS), encoding="utf-8")
    return {"dictionary": dictionary, "common": common, "freq": freq}


def _words_args(files: dict[str, Path], out: Path, *extra: str) -> list[str]:
    return [
        "words",
        "--dictionary", str(files["dictionary"]),
        "--frequency", str(files["freq"]),
        "--common-chars", str(files["common"]),
        "--out-dir", str(out),
        *extra,
    ]  # fmt: skip


class TestWordsCommand:
    def test_writes_a_pack_the_server_loads_and_can_deal_from(self, tmp_path: Path) -> None:
        files = _write_words_inputs(tmp_path)
        out = tmp_path / "packs"

        result = runner.invoke(app, _words_args(files, out))

        assert result.exit_code == 0, result.output
        assert f"{len(WORDS)} words" in result.output
        lexicon = load_lexicon_pack(out, "words")
        rules = Rules(unit=TileUnit.CHARACTER, min_set_size=2, max_dismantles=2, turn_seconds=90)
        deal = generate_deal(lexicon, rules, seats=3, rack_size=4, pile_size=2, seed=7)
        faces = [deal.tiles[t] for hand in deal.hands for t in hand]
        assert partition_exists(lexicon, rules, faces + [deal.tiles[t] for t in deal.pile])

    def test_exclusion_files_remove_words_and_characters(self, tmp_path: Path) -> None:
        files = _write_words_inputs(tmp_path)
        words_file, chars_file = tmp_path / "no_words.txt", tmp_path / "no_chars.txt"
        words_file.write_text("天空\n", encoding="utf-8")
        chars_file.write_text("球\n", encoding="utf-8")
        out = tmp_path / "packs"

        result = runner.invoke(
            app,
            _words_args(files, out, "--exclude-words", str(words_file), "--exclude-chars", str(chars_file)),
        )

        assert result.exit_code == 0, result.output
        texts = {e.text for e in load_lexicon_pack(out, "words").entries(TileUnit.CHARACTER)}
        assert "天空" not in texts
        assert not {"氣球", "地球"} & texts

    def test_the_pack_is_readable_by_the_user_the_container_runs_as(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        files = _write_words_inputs(tmp_path)
        modes: list[int] = []
        real_chmod = os.chmod

        def _record(path: str | Path, mode: int) -> None:
            modes.append(mode)
            real_chmod(path, mode)

        monkeypatch.setattr(os, "chmod", _record)

        result = runner.invoke(app, _words_args(files, tmp_path / "packs"))

        assert result.exit_code == 0, result.output
        assert modes == [0o644]

    def test_a_key_that_could_leave_the_directory_is_refused_and_writes_nothing(self, tmp_path: Path) -> None:
        files = _write_words_inputs(tmp_path)
        out = tmp_path / "packs"

        result = runner.invoke(app, _words_args(files, out, "--key", "../escape"))

        assert result.exit_code != 0
        assert not out.exists()
        assert not (tmp_path / "escape.json").exists()


class TestComponentsCommand:
    def _inputs(self, tmp: Path, pair_rows: str) -> list[str]:
        pairs, variants = tmp / "pair.csv", tmp / "variants.csv"
        pairs.write_text(PAIR_HEADER + pair_rows, encoding="utf-8-sig")
        variants.write_text(
            VARIANT_HEADER + "同一性變體,人/亻,人,U+4EBA,x,1,,\n同一性變體,人/亻,亻,U+4EBB,x,1,,\n",
            encoding="utf-8-sig",
        )
        return [
            "components",
            "--pair-table",
            str(pairs),
            "--variants",
            str(variants),
            "--out-dir",
            str(tmp / "packs"),
        ]

    def test_writes_components_that_the_lexicon_accepts_including_a_variant_form(
        self, tmp_path: Path
    ) -> None:
        args = self._inputs(tmp_path, "休,左右,亻,木,⿰亻木,6\n林,左右,木,木,⿰木木,8\n")

        result = runner.invoke(app, args)

        assert result.exit_code == 0, result.output
        lexicon = load_lexicon_pack(tmp_path / "packs", "components")
        assert lexicon.forms(TileUnit.COMPONENT, ["亻", "木"]) == ("休",)
        assert lexicon.forms(TileUnit.COMPONENT, ["人", "木"]) == ("休",)
        assert lexicon.forms(TileUnit.COMPONENT, ["木", "木"]) == ("林",)

    def test_writes_each_structure_so_a_placed_lookup_tells_order_and_shape_apart(
        self, tmp_path: Path
    ) -> None:
        args = self._inputs(tmp_path, "召,上下,刀,口,⿱刀口,5\n叨,左右,口,刀,⿰口刀,5\n")

        result = runner.invoke(app, args)

        assert result.exit_code == 0, result.output
        lexicon = load_lexicon_pack(tmp_path / "packs", "components")
        assert lexicon.has_structure()
        assert lexicon.placed_forms(["刀", "口"], Structure.TOP_BOTTOM) == ("召",)
        assert lexicon.placed_forms(["口", "刀"], Structure.LEFT_RIGHT) == ("叨",)
        assert lexicon.placed_forms(["口", "刀"], Structure.TOP_BOTTOM) == ()
        assert lexicon.forms(TileUnit.COMPONENT, ["口", "刀"]) == ("叨", "召")

    def test_a_pack_the_server_would_refuse_is_never_written(self, tmp_path: Path) -> None:
        packs = tmp_path / "packs"
        good = self._inputs(tmp_path, "休,左右,亻,木,⿰亻木,6\n")
        assert runner.invoke(app, good).exit_code == 0
        before = (packs / "components.json").read_bytes()

        bad = self._inputs(tmp_path, "休,左右,過長的部件字,木,⿰過長的部件字木,6\n")
        result = runner.invoke(app, bad)

        assert result.exit_code != 0
        assert isinstance(result.exception, LexiconInvalid)
        assert (packs / "components.json").read_bytes() == before
        assert list(packs.glob("*.tmp")) == []
