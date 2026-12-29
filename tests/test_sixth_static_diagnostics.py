"""Algebraic checks for the sixth-image refusal diagnostic; no FEM solve."""

import numpy as np
from scipy import sparse

from motor_ai_sim.simulation.sixth_static_diagnostics import image_failure


def _projection(pairs=()):
    groups = np.arange(24)
    for left, right in pairs:
        groups[right] = groups[left]
    _, columns = np.unique(groups, return_inverse=True)
    return sparse.coo_matrix(
        (np.ones(24), (np.arange(24), columns)),
        shape=(24, int(columns.max()) + 1),
    ).tocsr()


def _case(*, pairs=(), target_pairs=None):
    # Four disjoint six-DOF P2 triangles, two in each physical half.
    elements = np.arange(24).reshape(4, 6).T
    ids_s = np.arange(12)
    ids_r = np.arange(12, 24)
    swap = np.r_[np.arange(6, 12), np.arange(0, 6)]
    maps = [(ids_s, [(swap, np.ones(12))]),
            (ids_r, [(swap, np.ones(12))])]
    image = np.r_[np.arange(6, 12), np.arange(0, 6),
                  np.arange(18, 24), np.arange(12, 18)]
    angles = np.linspace(0.2, 2.8, 24)
    xy = np.vstack((np.cos(angles), np.sin(angles)))
    rhs = np.arange(1., 25.)
    pm = rhs / 4.
    source_pro = _projection(pairs)
    target_pro = _projection(pairs if target_pairs is None else target_pairs)
    return dict(
        frame=8, sixth=1, source_frame=0, maps=maps, sign=1,
        doflocs=xy, element_dofs=elements, nst=2, n_sectors=2,
        nu_base=np.full(4, 2.), tags=np.full(4, 4),
        sat_curves=({4: ((0., 0.), (1., 1.))},
                    {4: ((0., 0.), (1., 1.))}),
        rhs_reference=rhs, pm_reference=pm, operator_reference=rhs,
        rhs_current=rhs[image].copy(), pm_current=pm[image].copy(),
        operator_current=rhs[image].copy(),
        source_projection=source_pro,
        source_free=np.arange(source_pro.shape[1]),
        projection=target_pro,
        free=np.arange(target_pro.shape[1]),
        residual=0., allowed=1e-7, constraint=0.,
        stator_angle=-np.pi / 3, rotor_angle=-2 * np.pi / 7,
    )


def test_exact_p2_image_and_reduced_dual_covariance():
    out = image_failure(**_case())
    assert out["reduced_image_signed_permutation"]
    assert out["reduced_image_max_constraint_defect"] == 0.
    for name in ("rhs", "pm_rhs", "coil_rhs", "operator"):
        assert out[name + "_interior"] == 0.
        assert out[name + "_reduced"] == 0.
    assert out["stator_tested_elements"] == 2
    assert out["rotor_tested_elements"] == 2
    assert out["stator_unmapped_elements"] == 0
    assert out["rotor_unmapped_elements"] == 0

    negative = _case()
    negative["sign"] = -1
    for key in ("rhs_current", "pm_current", "operator_current"):
        negative[key] *= -1
    out = image_failure(**negative)
    assert out["reduced_image_signed_permutation"]
    for name in ("rhs", "pm_rhs", "coil_rhs", "operator"):
        assert out[name + "_interior"] == 0.
        assert out[name + "_reduced"] == 0.


def test_source_and_operator_perturbations_are_separated():
    case = _case()
    case["pm_current"][8] += .5
    case["rhs_current"][8] += .5
    out = image_failure(**case)
    assert out["pm_rhs_reduced"] > 0.
    assert out["rhs_reduced"] > 0.
    assert out["coil_rhs_reduced"] == 0.
    assert out["operator_reduced"] == 0.

    case = _case()
    case["operator_current"][8] += .5
    out = image_failure(**case)
    assert out["operator_reduced"] > 0.
    assert out["rhs_reduced"] == 0.
    assert out["native_residual_bulk"] > 0.


def test_connectivity_and_material_change_with_exact_node_coordinates():
    case = _case()
    case["element_dofs"] = case["element_dofs"].copy()
    case["element_dofs"][0, 1], case["element_dofs"][1, 0] = (
        case["element_dofs"][1, 0], case["element_dofs"][0, 1])
    out = image_failure(**case)
    assert out["stator_unmapped_elements"] > 0
    assert out["rotor_unmapped_elements"] == 0

    case = _case()
    case["nu_base"][1] = 3.
    case["tags"][1] = 5
    case["sat_curves"][0][5] = ((0., 0.), (2., 2.))
    out = image_failure(**case)
    assert out["stator_unmapped_elements"] == 0
    assert out["stator_changed_base_nu"] > 0
    assert out["stator_changed_bh_curve"] > 0
    assert out["stator_changed_tag"] > 0


def test_sector_seam_reduced_residual_and_bad_constraint_image():
    pairs = ((0, 1), (6, 7))
    case = _case(pairs=pairs)
    xy = case["doflocs"].copy()
    xy[:, 0] = (1., 0.)
    xy[:, 6] = (1., 0.)
    case["doflocs"] = xy
    case["operator_current"][0] += 1.
    case["operator_current"][2] += 2.
    out = image_failure(**case)
    assert out["reduced_image_signed_permutation"]
    assert out["rhs_reduced"] == 0.
    assert out["rhs_interior_rows"] < 24
    assert out["native_residual_seam"] > 0.
    assert out["native_residual_bulk"] > 0.

    bad = _case(pairs=pairs, target_pairs=((0, 2), (6, 7)))
    out = image_failure(**bad)
    assert not out["reduced_image_signed_permutation"]
    assert out["reduced_image_max_constraint_defect"] > 0.
    assert "rhs_reduced" not in out


def test_operator_split_and_cut_triangle_in_worst_row_star():
    class FakeP2:
        K_const = sparse.eye(24, format="csr")
        basis = type("Basis", (), {"dx": np.full((4, 2), 0.25)})()

        @staticmethod
        def Kpw(field):
            return None, []

    case = _case()
    source = np.arange(1., 25.)
    image = np.r_[np.arange(6, 12), np.arange(0, 6),
                  np.arange(18, 24), np.arange(12, 18)]
    case.update(p2=FakeP2(), reference_field=source,
                current_field=source[image].copy(),
                operator_reference=source.copy(),
                operator_current=source[image].copy(), source_residual=2e-8)
    # Row 1 is interior, while its incident triangle touches a sector cut.
    case["doflocs"][:, 0] = (0., 0.)
    case["operator_current"][1] += 0.5
    out = image_failure(**case)
    assert out["source_nonlinear_residual"] == 2e-8
    assert out["operator_constant_interior"] == 0.
    assert out["operator_nonlinear_interior"] > 0.
    assert out["operator_worst_star_total"] == 1
    assert out["operator_worst_star"][0]["seam_touching"]
    assert out["operator_worst_star"][0]["source_element"] == 1
    assert out["operator_worst_star"][0]["area_m2"] == 0.5
    assert out["stator_seam_unmapped_elements"] == 0
    assert out["origin_dofs"][0]["dof"] == 0
    assert out["origin_dofs"][0]["free_projection_columns"] == [0]
    assert len(out["operator_worst_star"][0]["dof_xy_m"]) == 6

    case["current_field"][1] += 0.25
    case["operator_current"][1] = case["current_field"][1]
    out = image_failure(**case)
    assert out["operator_constant_interior"] > 0.
    assert out["operator_nonlinear_interior"] == 0.


def test_origin_constant_commutator_uses_common_scale():
    k_const = sparse.diags(np.arange(1., 25.), format="lil")
    k_const[0, 1] = 3.
    k_const[1, 0] = 3.
    k_const[6, 7] = 1.
    k_const[7, 6] = 1.
    mesh = type("Mesh", (), {
        "p": np.array([[0., 1., -1.], [0., 0., 0.]]),
        "facets": np.array([[0, 0], [1, 2]]),
    })()
    class FakeP2:
        K_const = k_const.tocsr()
        basis = type("Basis", (), {
            "dx": np.full((4, 2), 0.25), "mesh": mesh,
            "facet_dofs": np.array([[1, 2]]),
        })()

        @staticmethod
        def Kpw(field):
            return None, []

    case = _case()
    case["doflocs"][:, 0] = (0., 0.)
    source = np.zeros(24)
    source[0] = 2.
    image = np.r_[np.arange(6, 12), np.arange(0, 6),
                  np.arange(18, 24), np.arange(12, 18)]
    current = source[image]
    case.update(p2=FakeP2(), reference_field=source,
                current_field=current,
                operator_reference=FakeP2.K_const @ source,
                operator_current=FakeP2.K_const @ current)
    out = image_failure(**case)
    assert out["first_cut_edge_midpoint_dofs"] == [1, 2]
    assert out["unpaired_cut_source_dofs"] == [0, 1, 2]
    assert out["constant_commutator_interior"] > 0.
    assert out["constant_unpaired_cut_contribution_interior"] == (
        out["constant_commutator_interior"])
    assert out["constant_after_unpaired_cut_removal_interior"] == 0.
