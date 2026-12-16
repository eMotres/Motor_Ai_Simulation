"""A weld shift of a cut vertex (2026-12-09: 73.6238 mm on theta = 0, 73.6 mm on theta = 180 deg of a 200 mm stator) is moved onto its partner; a real mismatch is not."""
import math

from motor_ai_sim.simulation.static3d.motor_mesh import CUT_SNAP_TOL_MM, cut_vertex_snap

A = math.pi                                   # the half sector (n_sectors 2)


def _ring(r0, rA):
    """a stator-like ring with one vertex on each cut line"""
    return [(70.6, 0.0), (r0, 0.0), (r0 * math.cos(1.0), r0 * math.sin(1.0)), (rA * math.cos(A), rA * math.sin(A)), (70.6 * math.cos(A), 70.6 * math.sin(A))]


def test_a_weld_shift_is_moved_onto_the_partner_on_the_other_cut():
    snap = cut_vertex_snap([_ring(73.6238, 73.6)], A)
    assert len(snap) == 1
    (src, dst), = snap.items()
    assert math.isclose(math.hypot(*src), 73.6, abs_tol=1e-6) and math.isclose(math.hypot(*dst), 73.6238, abs_tol=1e-9)
    assert math.isclose(math.atan2(dst[1], dst[0]), A, abs_tol=1e-9)            # moved along the cut line, not off it


def test_agreeing_cuts_and_a_real_mismatch_are_left_alone():
    assert cut_vertex_snap([_ring(73.6, 73.6)], A) == {}                      # nothing to do
    assert cut_vertex_snap([_ring(73.6 + 2 * CUT_SNAP_TOL_MM, 73.6)], A) == {} # not a weld: the strict check still refuses it
    assert cut_vertex_snap([[(1.0, 1.0), (2.0, 1.0), (2.0, 2.0)]], A) == {}    # no vertex on a cut at all
