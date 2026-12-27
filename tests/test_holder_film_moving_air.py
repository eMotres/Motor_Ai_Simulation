"""The bearing holder's film to the air: more air never cools less, and it starts from the still-air answer."""
import pytest

from motor_ai_sim.simulation import bearing_holder as bh

FACE = dict(t_wall_c=90.0, t_ambient_c=35.0, area_m2=0.05, char_len_m=0.2)
SPEEDS = (0.01, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 10.0, 15.0, 25.0, 40.0)


def film(v, **kw):
    return bh.holder_film(mode="wash" if v else "still", air_speed_mps=v, **{**FACE, **kw})


@pytest.mark.parametrize("wall", [40.0, 90.0, 160.0])
@pytest.mark.parametrize("length", [0.04, 0.2, 0.4])
def test_more_air_never_cools_less(wall, length):
    h = [film(v, t_wall_c=wall, char_len_m=length)["h"] for v in (0.0,) + SPEEDS]
    assert all(b >= a - 1e-9 for a, b in zip(h, h[1:])) and h[-1] > 2 * h[0]


def test_a_breath_of_air_is_the_still_answer():
    assert film(1e-4)["h"] == pytest.approx(film(0.0)["h"], rel=1e-3)


def test_radiation_stays_when_the_air_moves_and_follows_the_emissivity():
    painted, polished = film(6.0, emissivity=0.9), film(6.0, emissivity=0.0)
    assert polished["h_rad"] == 0.0 and painted["h_conv"] == pytest.approx(polished["h_conv"])
    assert painted["h"] == pytest.approx(painted["h_conv"] + painted["h_rad"]) and 6.0 < painted["h_rad"] < 10.0
    assert painted["G_W_per_K"] == pytest.approx(painted["h"] * FACE["area_m2"])


def test_in_a_strong_stream_the_forced_film_rules():
    f = film(40.0, emissivity=0.0)
    nu, _ = bh.cm.flat_plate_forced_nu(f["re"], bh.cm.air_properties(62.5).pr)
    assert f["nu"] == pytest.approx(nu, rel=0.01)
