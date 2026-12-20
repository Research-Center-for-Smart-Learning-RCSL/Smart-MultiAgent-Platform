"""The JSON log sink: the required fields, and that one odd field cannot lose the line."""

from __future__ import annotations

import datetime as dt
import enum
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from shared_kernel.logging.setup import _sink_factory


class _Color(enum.Enum):
    RED = "red"


def _emit(capsysbinary: pytest.CaptureFixture[bytes], **extra: Any) -> dict[str, Any]:
    parsed, _ = _emit_raw(capsysbinary, **extra)
    return parsed


def _emit_raw(capsysbinary: pytest.CaptureFixture[bytes], **extra: Any) -> tuple[dict[str, Any], bytes]:
    record = {
        "time": dt.datetime(2026, 12, 15, 9, 0, tzinfo=dt.UTC),
        "level": SimpleNamespace(name="INFO"),
        "extra": {"event": "probe", **extra},
        "message": "hello 世界",
        "exception": None,
    }
    _sink_factory("svc")(SimpleNamespace(record=record))
    out = capsysbinary.readouterr().out
    assert out.endswith(b"\n")
    assert out.count(b"\n") == 1
    parsed: dict[str, Any] = json.loads(out)
    return parsed, out


def test_a_line_is_one_json_object_with_the_required_fields(
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    line = _emit(capsysbinary)

    assert line["service"] == "svc"
    assert line["level"] == "info"
    assert line["event"] == "probe"
    assert line["msg"] == "hello 世界"
    assert line["ts"] == "2026-12-15T09:00:00+00:00"
    assert line["error"] is None


def test_values_json_cannot_encode_are_written_as_text_and_not_lost(
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    ident = uuid.uuid4()
    line = _emit(
        capsysbinary,
        id=ident,
        when=dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC),
        color=_Color.RED,
        raw=b"bytes",
        odd=object,
    )

    extra = line["extra"]
    assert extra["id"] == str(ident)
    assert extra["when"] == "2026-01-02T03:04:05+00:00"
    assert extra["color"] == "red"
    assert extra["raw"] == "bytes"
    assert extra["odd"] == str(object)


def test_a_list_of_long_strings_and_numbers_round_trips_intact(
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    mixed = ["x" * 4000, 1, 2, 3, "y" * 4000, 4.5, [["z" * 100, 7]] * 50]

    assert _emit(capsysbinary, mixed=mixed)["extra"]["mixed"] == mixed


def test_a_lone_surrogate_does_not_lose_the_line(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    assert _emit(capsysbinary, text="a\ud800b")["extra"]["text"]


def test_text_is_written_as_utf8_and_not_as_escapes(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    _, raw = _emit_raw(capsysbinary)

    assert "世界".encode() in raw
