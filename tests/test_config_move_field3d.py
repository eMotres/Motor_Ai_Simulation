"""Synthetic move, copy and rename checks for the shared 3-D point store."""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import config_move as CM


def _case(tmp_path, monkeypatch, *, mode="move", dry_run=False, global_scope=True):
    from motor_ai_sim import workspace

    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setattr(workspace, "shared_root", lambda: shared)
    path = shared / "field3d_points.json"
    entry = {"kind": "coupled", "numbers": {"torque_mean_Nm": 4.0},
             "history": [{"note": "old synthetic result"}]}
    original = {"Synthetic Motor Old": {"Config A": {"Point A": entry},
                                        "Config B": {"Point B": {"kind": "field"}}},
                "Other Synthetic Motor": {"Config C": {"Point C": {"kind": "body"}}}}
    path.write_text(json.dumps(original, indent=3), encoding="utf-8")
    old_die = "Synthetic Motor Old"
    new_die = old_die if mode == "rename" else "Synthetic Motor New"
    new_cfg = "Config D" if mode == "rename" else "Config A"
    ctx = CM.Ctx(fam=object(), die=old_die, cfg="Config A", dst=new_die,
                 src_dir=tmp_path / "dies" / old_die, dst_dir=tmp_path / "dies" / new_die,
                 dry_run=dry_run, copy=mode == "copy", glob_scope=global_scope,
                 ws_roots=[], new_cfg=new_cfg)
    return path, original, ctx


@pytest.mark.parametrize("mode", ["move", "copy", "rename"])
def test_field3d_config_rekey_preserves_entries_and_other_configurations(tmp_path, monkeypatch, mode):
    from motor_ai_sim import json_store

    path, original, ctx = _case(tmp_path, monkeypatch, mode=mode, dry_run=True)
    lock_for, locked = json_store.lock_for, []
    def counted(target):
        locked.append(target)
        return lock_for(target)
    monkeypatch.setattr(json_store, "lock_for", counted)
    ctx.src_dir.mkdir(parents=True, exist_ok=True)
    yaml_file = ctx.src_dir / "Config A.yaml"
    ledger_file = ctx.src_dir / ".duty_results.json"
    yaml_file.write_text("name: Config A\n", encoding="utf-8")
    ledger_file.write_text('{"synthetic": true}', encoding="utf-8")
    two_d_before = (yaml_file.read_bytes(), ledger_file.read_bytes())
    before = path.read_bytes()
    CM.step_field3d_points(ctx)
    assert path.read_bytes() == before
    assert [change["store"] for change in ctx.changes] == ["field3d_points"]
    ctx.dry_run = False
    CM.step_field3d_points(ctx)
    got = json.loads(path.read_text(encoding="utf-8"))
    assert got[ctx.dst][ctx.new_cfg] == original["Synthetic Motor Old"]["Config A"]
    assert got["Synthetic Motor Old"]["Config B"] == original["Synthetic Motor Old"]["Config B"]
    assert got["Other Synthetic Motor"] == original["Other Synthetic Motor"]
    assert ("Config A" in got["Synthetic Motor Old"]) is (mode == "copy")
    assert (yaml_file.read_bytes(), ledger_file.read_bytes()) == two_d_before
    assert locked == [path, path]
    for undo in reversed(ctx.undo):
        undo()
    assert path.read_bytes() == before


def test_field3d_config_step_is_only_for_shared_catalogue(tmp_path, monkeypatch):
    path, _original, ctx = _case(tmp_path, monkeypatch, global_scope=False)
    before = path.read_bytes()
    CM.step_field3d_points(ctx)
    assert path.read_bytes() == before and not ctx.changes
    assert CM.step_field3d_points in CM.GLOBAL_STEPS and CM.step_field3d_points not in CM.LOCAL_STEPS


@pytest.mark.parametrize("broken", ["{broken", "[]", '{"Synthetic Motor Old": []}',
                                           '{"Synthetic Motor Old": {"Config A": []}}',
                                           '{"Synthetic Motor Old": {"Config A": {"Point A": 4}}}',
                                           '{"Synthetic Motor Old": {"Config A": {"Point A": {}}}, "Other Synthetic Motor": []}'])
def test_field3d_config_step_refuses_broken_store_without_touching_it(tmp_path, monkeypatch, broken):
    path, _original, ctx = _case(tmp_path, monkeypatch)
    path.write_text(broken, encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(CM.MoveBlocked):
        CM.step_field3d_points(ctx)
    assert path.read_bytes() == before


@pytest.mark.parametrize("mode", ["move", "copy", "rename"])
def test_field3d_config_step_refuses_target_collision(tmp_path, monkeypatch, mode):
    path, original, ctx = _case(tmp_path, monkeypatch, mode=mode)
    original.setdefault(ctx.dst, {})[ctx.new_cfg] = {"Point X": {"kind": "field"}}
    path.write_text(json.dumps(original), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(CM.MoveBlocked, match="already has entries"):
        CM.step_field3d_points(ctx)
    assert path.read_bytes() == before


def test_field3d_config_transaction_restores_store_after_later_failure(tmp_path, monkeypatch):
    path, _original, ctx = _case(tmp_path, monkeypatch)
    before = path.read_bytes()
    def fail(_ctx):
        raise RuntimeError("synthetic later step")
    monkeypatch.setattr(CM, "preflight", lambda *a, **k: None)
    monkeypatch.setattr(CM, "workspace_roots", lambda *a, **k: [])
    monkeypatch.setattr(CM, "LOCAL_STEPS", ())
    monkeypatch.setattr(CM, "GLOBAL_STEPS", (CM.step_field3d_points, fail))
    monkeypatch.setattr(CM, "ARCHIVE_STEPS", (lambda _ctx: None, lambda _ctx: None))
    with pytest.raises(RuntimeError, match="synthetic later step"):
        CM._run_locked(ctx.fam, ctx.die, ctx.cfg, ctx.dst, src_dir=ctx.src_dir, dst_dir=ctx.dst_dir,
                       dry_run=False, copy=False, glob_scope=True, actor="synthetic", new_cfg="", runs_fallback=None)
    assert path.read_bytes() == before
