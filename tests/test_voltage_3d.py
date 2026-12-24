"""Every peak voltage a reader sees is the 3-D corrected one, corrected exactly once (owner 2026-12-15; TASK_voltage_3d_everywhere).

The trap the task names: ``result.v_ll_peak_v`` is stored MULTIPLIED by the factor when it carries ``end3d_k`` (the Simulation card
saves it so) and plain 2-D otherwise.  Three duties of one synthetic configuration - stamped, 2-D with a known factor, and the same
2-D duty on a configuration without any factor - must show the same number in the voltage helper, the project sim view, the catalog
tree, the datasheet, the report's voltage gate, the motor specification table and the MCP headline."""
import io

import pytest

from motor_ai_sim import voltage_3d as V

K_NOW = 0.92
STAMPED = {"name": "stamped", "mode": "motor", "rpm": 3000, "current_arms": 10.0,
           "result": {"v_ll_peak_v": 90.0, "end3d_k": 0.9, "v_phase_peak_v": 54.0}, "summary": {"V_line_peak_V": 100.0}}
PLAIN = {"name": "plain", "mode": "motor", "rpm": 3000, "current_arms": 10.0,
         "result": {"v_ll_peak_v": 100.0, "v_phase_peak_v": 60.0}, "summary": {"V_line_peak_V": 100.0}}
SUMMARY_ONLY = {"name": "summary only", "rpm": 3000, "summary": {"V_line_peak_V": 100.0, "end3d": {"k_flux": 0.95}}}
DIE_DOC = {"geometry": {"stator_diameter": 40, "motor_length": 40, "num_slots": 12, "num_poles": 14}}


def _cfg(*duties):
    return {"winding": {"star_delta": "star"}, "duties": [dict(d) for d in duties]}


# ── the helper ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_stamped_result_is_corrected_once_by_the_current_factor():
    # 2026-12-24: the stamp says by what the stored number was multiplied, so its 2-D value is known; the CURRENT factor of the
    # machine (the flux linked by the coils) is applied to that, once.  No current factor: the number stays as stored.
    assert V.peak(STAMPED, None) == {"v": 90.0, "v_2d": pytest.approx(100.0), "k": 0.9, "k_v": 0.9,
                                     "basis": "3d", "source": "result"}
    assert V.peak(STAMPED, K_NOW) == {"v": pytest.approx(92.0), "v_2d": pytest.approx(100.0), "k": K_NOW, "k_v": K_NOW, "basis": "3d",
                                      "source": "result"}


def test_unstamped_result_takes_the_current_factor_else_its_summary_factor_else_stays_2d():
    assert V.peak(PLAIN, K_NOW)["v"] == pytest.approx(92.0) and V.peak(PLAIN, K_NOW)["basis"] == "3d"
    with_summary_k = {**PLAIN, "summary": {"V_line_peak_V": 100.0, "end3d": {"k_flux": 0.95}}}
    assert V.peak(with_summary_k, None)["v"] == pytest.approx(95.0)
    assert V.peak(with_summary_k, K_NOW)["v"] == pytest.approx(92.0)          # the current passport wins
    assert V.peak(PLAIN, None) == {"v": 100.0, "v_2d": 100.0, "k": None, "k_v": None, "basis": "2d", "source": "result"}
    assert V.peak(SUMMARY_ONLY, None)["v"] == pytest.approx(95.0) and V.peak(SUMMARY_ONLY)["source"] == "summary"
    assert V.peak({}, K_NOW) == {"v": None, "v_2d": None, "k": None, "k_v": None, "basis": None, "source": None}
    assert V.peak(PLAIN, 3.0)["basis"] == "2d"                                   # a factor outside the band is refused
    assert V.phase_peak(STAMPED, None) == 54.0
    assert V.phase_peak(STAMPED, K_NOW) == pytest.approx(55.2) and V.phase_peak(PLAIN, K_NOW) == pytest.approx(55.2)


# ── the same number in every reader ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def k_now(monkeypatch):
    box = {"k": K_NOW}
    monkeypatch.setattr(V, "config_k_flux", lambda die_doc, cfg_doc: box["k"])
    return box


EXPECT = {K_NOW: {"stamped": 92.0, "plain": 92.0}, None: {"stamped": 90.0, "plain": 100.0}}


@pytest.mark.parametrize("k", [K_NOW, None])
def test_sim_view_and_catalog_tree(k_now, k):
    from motor_ai_sim.development import sim_view
    from motor_ai_sim.routes import family
    k_now["k"] = k
    view = sim_view.points_for("D", "C", _cfg(STAMPED, PLAIN), DIE_DOC, stored={})
    got = {d["name"]: d["v_ll_peak"] for d in view["duties"]}
    assert {n: x["v"] for n, x in got.items()} == pytest.approx(EXPECT[k])
    assert got["plain"]["basis"] == ("3d" if k else "2d") and got["stamped"]["basis"] == "3d"
    assert {d["name"]: d["result"]["v_ll_peak_v"] for d in view["duties"]} == {"stamped": 90.0, "plain": 100.0}   # stored, untouched
    row = family._build_config_row(DIE_DOC, _cfg(STAMPED, PLAIN), "C", {})
    assert {d["name"]: d["v_ll_peak"]["v"] for d in row["duties"]} == pytest.approx(EXPECT[k])


@pytest.mark.parametrize("k", [K_NOW, None])
def test_datasheet_rows(k_now, k):
    from openpyxl import load_workbook
    from motor_ai_sim.datasheet import build_datasheet
    k_now["k"] = k
    cfg = {**_cfg(STAMPED, PLAIN), "battery": {"v_min": 120.0, "v_nom": 140.0, "v_max": 160.0}}
    ws = load_workbook(io.BytesIO(build_datasheet(die="D", cfg="C", die_doc=DIE_DOC, cfg_doc=cfg)))["Motor card"]
    rows = {str(r[0].value): [c.value for c in r[1:3]] for r in ws.iter_rows() if r[0].value}
    head = [str(x) for x in rows[next(lbl for lbl in rows if [str(v) for v in rows[lbl]] in (["stamped", "plain"], ["plain", "stamped"]))]]
    want = [EXPECT[k][n] for n in head]                     # the card orders the duties itself: read the header row
    assert [float(x) for x in rows["Minimum bus voltage (V)"]] == pytest.approx(want, abs=0.06)
    assert [float(x) for x in rows["Margin at empty pack (V)"]] == pytest.approx([120.0 - v for v in want], abs=0.06)


def test_report_gate_never_corrects_a_stamped_result_twice():
    from motor_ai_sim import report as R
    col = {"duty": "stamped", "d": {"rpm": 3000}, "result": {"v_ll_peak_v": 90.0, "end3d_k": 0.9}, "res": {},
           "em": {"end3d": {"k_flux": 0.9}}}                      # no solved peak in the column: the stored result speaks
    ctx = R._warning_context(col, mats={}, batt={"v_min": 600.0, "v_max": 700.0}, brg=None, max_speed_rpm=20000.0,
                             mag_lim=180.0, mag_note="", ins_lim=200.0, ins_note="", cold_k=1.0, cold_note="")
    assert ctx["v_line_peak_v"] == pytest.approx(90.0) and ctx["v_line_peak_2d_v"] == pytest.approx(100.0)
    col2 = {"duty": "solved", "d": {"rpm": 3000}, "result": {}, "res": {}, "em": {"V_line_peak_V": 100.0, "end3d": {"k_flux": 0.92}}}
    ctx2 = R._warning_context(col2, mats={}, batt={"v_min": 600.0, "v_max": 700.0}, brg=None, max_speed_rpm=20000.0,
                              mag_lim=180.0, mag_note="", ins_lim=200.0, ins_note="", cold_k=1.0, cold_note="")
    assert ctx2["v_line_peak_v"] == pytest.approx(92.0) and ctx2["k_3d"] == pytest.approx(0.92)


@pytest.mark.parametrize("k", [K_NOW, None])
def test_motor_spec_and_mcp(k):
    from motor_ai_sim import mcp_tools
    from motor_ai_sim.production import motor_spec
    for d in (STAMPED, PLAIN):
        assert mcp_tools._duty_headline(dict(d), k)["line_voltage_peak_v"] == pytest.approx(EXPECT[k][d["name"]])
    assert mcp_tools._duty_headline(dict(PLAIN), k)["line_voltage_basis"] == ("3d" if k else "2d")
    rows = motor_spec._duty_rows(PLAIN, None, k)
    assert next(r["value"] for r in rows if r["key"] == "v_min_V") == pytest.approx(EXPECT[k]["plain"], abs=0.06)
    rows = motor_spec._duty_rows(STAMPED, None, k)
    assert next(r["value"] for r in rows if r["key"] == "v_min_V") == pytest.approx(EXPECT[k]["stamped"], abs=0.06)
    table = {"duties": {"peak": None, "optimal": {"name": "plain", "voltage_basis": "3d" if k else "2d"}}}
    assert any("Battery Voltage" in n["en"] for n in motor_spec.build_notes(table)) is (k is None)


# ── Kv: the same stamp rule, Kv = rpm / V so the 3-D Kv is the 2-D one / k (follow-up, coordinator 2026-12-15) ──────────

KV_STAMPED = {"name": "stamped", "rpm": 3000, "result": {"kv_rpm_per_v": 50.0, "end3d_k": 0.9, "kv_is_noload": 1},
              "summary": {"KV_noload_rpm_per_V_line": 45.0}}
KV_PLAIN = {"name": "plain", "rpm": 3000, "result": {"kv_rpm_per_v": 45.0, "kv_is_noload": 1}, "summary": {"KV_noload_rpm_per_V_line": 45.0}}
KV_SUMMARY = {"name": "summary", "rpm": 3000, "summary": {"KV_noload_rpm_per_V_line": 45.0, "end3d": {"k_flux": 0.9}}}


def test_kv_helper():
    assert V.kv(KV_STAMPED, None)["v"] == 50.0 and V.kv(KV_STAMPED, None)["v_2d"] == pytest.approx(45.0)
    assert V.kv(KV_STAMPED, K_NOW)["v"] == pytest.approx(45.0 / K_NOW)                     # divided once, by the current factor
    assert V.kv(KV_PLAIN, K_NOW)["v"] == pytest.approx(45.0 / K_NOW) and V.kv(KV_PLAIN, K_NOW)["basis"] == "3d"
    assert V.kv(KV_PLAIN, None) == {"v": 45.0, "v_2d": 45.0, "k": None, "basis": "2d", "source": "result", "noload": True}
    assert V.kv(KV_SUMMARY, None)["v"] == pytest.approx(50.0) and V.kv(KV_SUMMARY)["noload"] is True
    assert V.kv({}, K_NOW)["v"] is None


@pytest.mark.parametrize("k", [K_NOW, None])
def test_kv_in_every_reader(k_now, k):
    from openpyxl import load_workbook
    from motor_ai_sim import mcp_tools, support_catalog
    from motor_ai_sim.datasheet import build_datasheet
    from motor_ai_sim.kv_kt import KT_TIMES_KV
    from motor_ai_sim.production import motor_spec
    k_now["k"] = k
    want = 45.0 / k if k else 45.0
    ws = load_workbook(io.BytesIO(build_datasheet(die="D", cfg="C", die_doc=DIE_DOC, cfg_doc=_cfg(KV_PLAIN))))["Motor card"]
    rows = {str(r[0].value): r[1].value for r in ws.iter_rows() if r[0].value}
    assert float(rows["Motor constant KV (rpm/V)"]) == pytest.approx(want, abs=0.06)
    t = motor_spec.build_table(die="D", config="C", die_doc=DIE_DOC, cfg_doc=_cfg(KV_PLAIN, {**KV_PLAIN, "name": "rated"}), k_flux=k)
    kv_row = next(r for s in t["sections"] for r in s["rows"] if r["key"] == "kv_rpm_V")
    assert kv_row["value"] == pytest.approx(want, abs=0.06)
    served = {**KV_PLAIN, **({"v_ll_peak": {"v": 1.0, "basis": "3d", "k": k}} if k else {})}
    text = support_catalog._kv_kt(served)
    assert ("KV %s rpm/V" % support_catalog._n(want, 1)) in text and ("Kt %s" % support_catalog._n(KT_TIMES_KV / want, 3)) in text
    assert support_catalog._kv_kt({**KV_STAMPED, "v_ll_peak": {"v": 1.0, "basis": "3d", "k": 0.9}}).startswith("KV 50 rpm/V")
