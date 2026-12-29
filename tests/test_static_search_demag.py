"""Static candidate demag: exact triangle images and server-only field check."""
from __future__ import annotations


import numpy as np
import pytest

from motor_ai_sim.simulation.demag import MagnetDemag
from motor_ai_sim.simulation.field_ops import MU0
from motor_ai_sim.simulation.static_search_demag import (
    magnet_image_orbits, settle_static_demag, worst_components)
from motor_ai_sim.simulation.time_periodic import cycle_min_br


@pytest.mark.parametrize("count", (5, 7))
def test_magnet_orbits_follow_actual_image_order(count):
    # Six quadratic DOFs per triangle; one cut alias maps to the same source.
    edofs = np.arange(6 * count).reshape(count, 6).T
    rotor = np.arange(6 * count + 1)
    images = []
    for turn in range(1, 6):
        source = np.arange(rotor.size)
        for target in range(count):
            source[6 * target:6 * target + 6] = (
                np.arange(6 * ((target + turn) % count),
                          6 * ((target + turn) % count) + 6))
        source[-1] = source[0]  # unused cut alias need not be bijective
        images.append((source, np.ones(rotor.size)))
    orbits, elements, permutation = magnet_image_orbits(
        edofs, rotor, images, np.arange(count))
    assert len(orbits) == 1
    assert len(orbits[0]) == count
    br = np.linspace(0.7, 1.0, count)
    assert np.allclose(cycle_min_br(br, elements, permutation), br.min())


def test_incomplete_magnet_image_refuses():
    edofs = np.arange(12).reshape(2, 6).T
    rotor = np.arange(12)
    bad = np.zeros(12, int)
    with pytest.raises(ValueError, match="exact sixth image|bijective"):
        magnet_image_orbits(edofs, rotor, [(bad, bad)] * 5, np.arange(2))


def _native_two_element_state():
    dm = MagnetDemag.__new__(MagnetDemag)
    dm.mesh = None
    dm.br = np.ones(2)
    hs = np.array([-1e6, -5e5, 0.0])
    bs = np.array([-0.25, 0.68, 1.0])
    dm.mags = [dict(tag=100, idx=np.arange(2), Mx=1.0 / MU0,
                    My=0.0, Mm=1.0 / MU0, Br0=1.0, mu_r=1.05,
                    mu_rec_c=1.05, hs=hs, Js=bs - MU0 * hs)]
    dm.H_first = np.full(2, np.nan)
    dm.H_worst = np.full(2, np.inf)
    dm.seen = {}
    return dm


def test_native_worst_field_and_frozen_br_ratchet():
    dm = _native_two_element_state()
    # Each element's worst field occurs at a different sampled position.
    fields = [(-8e5, -4e5), (-4e5, -8e5)]
    samples = [(1.0 + MU0 * 1.05 * np.asarray(h), np.zeros(2)) for h in fields]
    bx, _, worst = worst_components(dm, samples)
    assert np.allclose(worst, [-8e5, -8e5])
    assert np.allclose(bx, [samples[0][0][0], samples[1][0][1]])
    before = dm.br.copy()
    report = settle_static_demag(dm, samples,
                                 image=(np.arange(2), np.array([1, 0])))
    assert report["positions_checked"] == 2
    assert np.all(dm.br <= before)
    assert np.allclose(dm.br, dm.br.min())
    frozen = dm.br.copy()
    check = _native_two_element_state()
    check.br[:] = frozen
    settle_static_demag(check, samples)
    assert np.array_equal(dm.br, frozen)  # disposable final screen
    with pytest.raises(ValueError, match="at least one solved field"):
        worst_components(dm, [])


