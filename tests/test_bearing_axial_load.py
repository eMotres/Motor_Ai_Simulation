"""A deep groove ball bearing under an axial load, by SKF's own form.

SKF, "The SKF model for calculating the frictional moment" (cdn.skfmediahub.skf.com/api/public/0901d1968065e9e7),
table 1a (forms) and table 2a (constants).  The reference below is written out from the document with the constants
typed in here, so neither a changed card nor a changed form can move both sides together.
"""
from __future__ import annotations

import copy
import math

import pytest

from motor_ai_sim import bearings as brg

#: card -> (d_m [mm], C_0 [N], R1, R2, S1, S2), table 2a rows 62 and 617/618
SKF = {
    "6209-2Z": (65.0, 21600.0, 3.9e-7, 1.7, 3.23e-3, 36.5),
    "61814-2RZ": (80.0, 10000.0, 4.7e-7, 1.7, 6.50e-3, 0.78),
}


def _by_the_document(card, rpm, fr, fa, nu):
    dm, c0, r1, r2, s1, s2 = SKF[card.name]
    sin_a = math.sin(math.radians(24.6 * (fa / c0) ** 0.24))
    g_rr = r1 * dm ** 1.96 * (fr + r2 / sin_a * fa) ** 0.54
    g_sl = s1 * dm ** -0.145 * (fr ** 5 + s2 * dm ** 1.5 / sin_a * fa ** 4) ** (1 / 3)
    ish = 1 / (1 + 1.84e-9 * (rpm * dm) ** 1.28 * nu ** 0.64)
    rs = math.exp(-6e-8 * nu * rpm * (card.d + card.D) * math.sqrt(3.1 / (2 * (card.D - card.d))))
    bl = math.exp(-2.6e-8 * (rpm * nu) ** 1.4 * dm)                   # p. 5, mixed lubrication
    mu = bl * 0.12 + (1 - bl) * 0.05
    return ish * rs * g_rr * (rpm * nu) ** 0.6 * 1e-3, g_sl * mu * 1e-3


@pytest.mark.parametrize("name", sorted(SKF))
@pytest.mark.parametrize("fr, fa", [(0.0, 300.0), (1000.0, 1500.0), (2000.0, 1500.0), (50.0, 100.0)])
def test_the_axial_form_is_the_document_s(name, fr, fa):
    card = brg.get_bearing(name)
    f = brg.friction(card, rpm=2600.0, f_r_n=fr, f_a_n=fa, nu_mm2_s=25.0)
    m_rr, m_sl = _by_the_document(card, 2600.0, fr, fa, 25.0)
    assert f["M_rr_Nm"] == pytest.approx(m_rr, rel=1e-9)
    assert f["M_sl_Nm"] == pytest.approx(m_sl, rel=1e-9)
    assert "deep groove axial" in f["rolling_form"] and "deep groove axial" in f["sliding_form"]
    assert f["alpha_F_deg"] == pytest.approx(24.6 * (fa / SKF[name][1]) ** 0.24)
    assert not any("equivalent radial" in n for n in f["notes"])


@pytest.mark.parametrize("rpm, factor", [(3000.0, 1.0), (300.0, 1.805), (100.0, 2.243), (10.0, 2.393)])
def test_a_slow_bearing_slides_on_its_asperities(rpm, factor):
    """At 100 rpm the film of a 61814 is thin and the sliding part is more than twice the full-film one."""
    f = brg.friction(brg.get_bearing("61814-2RZ"), rpm=rpm, f_r_n=0.0, f_a_n=300.0, nu_mm2_s=25.0)
    assert f["mu_sl"] == pytest.approx(0.05 * factor, rel=0.001)
    _rr, m_sl = _by_the_document(brg.get_bearing("61814-2RZ"), rpm, 0.0, 300.0, 25.0)
    assert f["M_sl_Nm"] == pytest.approx(m_sl, rel=1e-9)


def test_the_breakaway_moment_uses_the_starting_coefficient():
    f = brg.friction(brg.get_bearing("61814-2RZ"), rpm=0.0, f_r_n=0.0, f_a_n=300.0, nu_mm2_s=25.0)
    assert f["mu_sl"] == pytest.approx(0.15) and f["M_rr_Nm"] == 0.0 and f["P_W"] == 0.0


def test_the_loss_of_the_6209_worked_by_hand():
    f = brg.friction(brg.get_bearing("6209-2Z"), rpm=2600.0, f_r_n=1000.0, f_a_n=1500.0, nu_mm2_s=25.0)
    assert f["P_W"] == pytest.approx(58.3, abs=0.1)


@pytest.mark.parametrize("name", [n for n in brg.list_bearings() if brg.get_bearing(n).type == "deep_groove"])
def test_without_an_axial_load_the_new_constants_change_nothing(name):
    card = brg.get_bearing(name)
    old = copy.deepcopy(card)
    del old.friction["R2"], old.friction["S2"]
    kw = dict(rpm=3000.0, f_r_n=40.0, nu_mm2_s=25.0)
    new, was = brg.friction(card, **kw), brg.friction(old, **kw)
    assert new == was
    assert new["alpha_F_deg"] is None


@pytest.mark.parametrize("missing", ["R2", "S2", "C0"])
def test_a_card_without_the_axial_constants_keeps_its_number_and_its_warning(missing):
    card = copy.deepcopy(brg.get_bearing("61814-2RS1"))
    if missing == "C0":
        card.C0_kn = None
    else:
        del card.friction[missing]
    f = brg.friction(card, rpm=3000.0, f_r_n=20.0, f_a_n=300.0, nu_mm2_s=25.0)
    as_radial = brg.friction(card, rpm=3000.0, f_r_n=320.0, nu_mm2_s=25.0)
    assert f["M_total_Nm"] == as_radial["M_total_Nm"]
    assert any("equivalent radial" in n for n in f["notes"])


def test_an_angular_contact_card_keeps_its_own_form():
    f = brg.friction(brg.get_bearing("7010 CE/HCP4A"), rpm=3000.0, f_r_n=50.0, f_a_n=200.0, nu_mm2_s=25.0)
    assert f["rolling_form"].startswith("SKF table 2 axial form")
    assert f["alpha_F_deg"] is None
