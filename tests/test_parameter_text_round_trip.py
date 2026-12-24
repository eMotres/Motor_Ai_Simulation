"""A number written into a parameter file reads back as the same number.

``%g`` keeps six significant digits.  A ``wire_omit`` mask (one bit per position of the strip grid) of a coil with an empty
position in its third row or below is larger than that: 1048576 was written as 1.04858e+06, read back as 1048580 - one more
empty position, so another number of turns - and offered for saving as a change (2026-12-24).
"""
from __future__ import annotations

import asyncio
import importlib.util
import io
from pathlib import Path

import pytest
from fastapi import UploadFile

from motor_ai_sim import cad_params as CP
from motor_ai_sim.cad import store
from motor_ai_sim.config import get_config
from motor_ai_sim.routes import fusion as F
from motor_ai_sim.winding import WIRE_OMIT_COLS, WIRE_OMIT_MAX_ROWS, wire_omit_mask

MASKS = [wire_omit_mask([(r, c)]) for r in range(WIRE_OMIT_MAX_ROWS) for c in range(WIRE_OMIT_COLS)] + \
        [wire_omit_mask([(0, 0), (2, 4), (5, 7)])]
VALUES = [0.0, 0.035, 0.1 + 0.2, 1.0 / 3.0, 150.0, 1234.5678, -0.13, 1e-6]


@pytest.mark.parametrize("value", MASKS + VALUES)
def test_the_text_of_a_value_is_the_value(value):
    text = store.number_text(value)
    assert float(text) == pytest.approx(float(value), rel=1e-11, abs=0.0 if value else 1e-12)
    if float(value).is_integer():
        assert int(text) == int(value)
    assert float(CP.expression_of(value, "mm").split()[0]) == float(text)
    assert F._parse_expression(text, "")[0] == float(text)          # the import reads every form we write


def test_ordinary_dimensions_look_as_before():
    for v, text in ((36.0, "36"), (0.34, "0.34"), (0.035, "0.035"), (5.45, "5.45"), (0.1 + 0.2, "0.3")):
        assert store.number_text(v) == text


def test_the_fusion_file_of_a_coil_with_an_empty_position_changes_nothing(monkeypatch):
    mask = wire_omit_mask([(2, 4)])
    assert mask == 1048576
    cfg = dict(get_config())
    cfg["geometry"] = dict(cfg.get("geometry") or {}, num_wires_per_slot=3, wire_split=5, wire_omit=mask)
    monkeypatch.setattr(F, "get_config", lambda: cfg)
    text = bytes(F.export_params_csv().body).decode("utf-8-sig")
    assert any(line.startswith("wire_omit,,1048576,1048576,") for line in text.splitlines())
    up = UploadFile(filename="p.csv", file=io.BytesIO(text.encode("utf-8")))
    out = asyncio.run(F.import_params(file=up, dry_run=1, _admin={"role": "admin"}))
    assert out["applied"] == {} and out["refused"] == {}


def test_the_fusion_side_table_writes_the_same_text():
    p = Path(__file__).resolve().parents[1] / "scripts" / "fusion_param_common.py"
    spec = importlib.util.spec_from_file_location("fusion_param_common_test", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for v in MASKS + VALUES:
        assert mod.num(v) == store.number_text(v)
