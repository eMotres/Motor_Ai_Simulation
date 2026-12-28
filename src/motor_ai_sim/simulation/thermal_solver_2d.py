"""Steady-state 2-D heat-conduction solver (thermal twin of the EM FEM).

Solves  -∇·(K ∇T) = q  on the SAME triangular mesh the electromagnetic solver
produces, with the EM losses as the volumetric heat source q [W/m³] and one Robin
(convection) boundary condition per COOLED SURFACE:

        -K ∂T/∂n = h · (T - T_sink)            on each cooled surface

It reuses scikit-fem (the project's FEM library) exactly like fem_solver_2d:
ElementTriP1 temperature, per-element material data carried as ElementTriP0
fields, and the convection terms assembled on per-surface FacetBases.  The
far-field outer-air ring (DOM_OUTER) and the gap air are dropped so the mesh
boundary IS the cooled hardware.

WHAT CHANGED 2026-09-07 (and why)
=================================
1. **K is a TENSOR, not a scalar.**  A hoop-wound carbon retaining sleeve is the
   most anisotropic thing in the machine: ~0.8 W/m·K through its thickness and
   ~7 W/m·K along the fibres.  Averaging those into one number is not a small
   error — the radial value is what stands between the rotor and the only heat
   path it has, and the hoop value is what smears the magnet hotspots round the
   circumference.  Each element therefore carries (k_radial, k_tangential) and
   the bilinear form builds the 2×2 tensor

        K = k_r · r̂ r̂ᵀ  +  k_t · (I − r̂ r̂ᵀ)

   in the LOCAL cylindrical frame at each quadrature point.  Isotropic elements
   pass k_r = k_t and the form collapses to k·∇u·∇v exactly, so there is one code
   path and no branch to get wrong.

2. **A LIST of Robin surfaces, not one.**  The user's rotor is cooled through the
   shaft ("The rotor will have to be cooled mainly through the shaft"), so the innermost
   closed boundary — the shaft bore when the shaft is a tube, the rotor inner
   radius when the shaft is excluded — is a first-class cooled surface with its
   own h and its own sink.

3. **The heat budget is REPORTED.**  Every surface comes back with its
   facet-integrated ∫h(T−T_sink)dA in watts, the gap bridge comes back with the
   watts crossing it rotor→stator, and the volume integral of q comes back as the
   heat that went in.  Without those three numbers "the rotor runs at 180 °C" is
   an assertion; with them it is an answer that closes.

4. **A LUMPED VOLUME SINK, for the one AXIAL path that is real.**  The user's
   ruling (2026-09-07): *"end faces and end windings — only for the shaft,
   everything else spins inside the motor"* — the rotor's end faces and the end windings turn
   inside a CLOSED housing and have nowhere to send their heat, so there is
   nothing to model there; the SHAFT sticks out through the bearings and its
   exposed length loses heat to the room.  ``volume_sinks`` is how a 2-D
   cross-section carries that: one conductance in W/K, spread over the elements
   of the named domains, reported as watts of its own.

PHYSICS NOTES
- Pure 2-D in-plane conduction → the temperature field is independent of stack
  length (both K and f scale with it).  Axial heat paths that stay INSIDE the
  housing are lumped into the surface convection coefficients; the shaft's
  exposed stubs, which do not, are a ``volume_sinks`` entry.  Heat FLOWS, which
  do not cancel, are per unit depth internally and multiplied by ``length_m``
  once, at the end.
- Steady state: gives the equilibrium temperature map for a constant loss set.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np


#: The slip-line tie's own thickness, as a fraction of the mechanical clearance
#: (see ``slip_r_m`` below): small enough that the tie adds 0.1 % to the gap's
#: resistance, large enough that its links (some 100 W/m.K) stay within an order
#: of magnitude of the metal's own stiffness entries.
SLIP_TIE_FRACTION = 1.0e-3


def solve_steady_thermal(
    P_m: np.ndarray,            # (2, n_nodes)  node coords [m]
    tri: np.ndarray,            # (3, n_elem)   node indices per triangle
    cell_tags: np.ndarray,      # (n_elem,)     domain tag per triangle
    k_elem: np.ndarray,         # (n_elem,)     thermal conductivity [W/m·K]
    q_elem: np.ndarray,         # (n_elem,)     volumetric heat source [W/m³]
    *,
    drop_tags: Iterable[int],   # domain tags to exclude (outer air + the gap/air)
    r_housing_m: float,         # stator outer radius [m] — convection surface
    rotor_outer_m: float,       # rotor OD [m] INCLUDING any sleeve — bridge inner ring
    stator_inner_m: float,      # stator bore [m] — gap-bridge outer ring
    gap_k: float,               # effective air-gap conductivity [W/m·K]
    h_conv: float = 0.0,        # legacy single-surface convection coefficient
    t_ambient: float = 25.0,    # legacy single-surface sink [°C]
    surfaces: Optional[Sequence[Dict[str, Any]]] = None,
    k_radial_elem: Optional[np.ndarray] = None,   # (n_elem,) radial k, or None
    length_m: float = 1.0,      # stack length [m] — scales the reported WATTS
    slot_ins_k: float = 0.14,   # slot-liner conductivity [W/m·K] — stator-side islands
    slot_ins_d_m: float = 2.5e-4,  # slot-liner thickness [m]
    slip_r_m: float = 0.0,      # sliding-band radius [m] — 0 = no slip-line tie
    coil_mask: Optional[np.ndarray] = None,   # (n_elem,) bool — the winding
    volume_sinks: Optional[Sequence[Dict[str, Any]]] = None,
    lumped_nodes: Optional[Sequence[Dict[str, Any]]] = None,
    node_links: Optional[Sequence[Dict[str, Any]]] = None,
    heat_by_tag_capture: Optional[Dict[int, float]] = None,
) -> Dict[str, Any]:
    """Return the solved sub-mesh, its temperature field and its heat budget.

    ``surfaces`` is the cooled-surface list; each entry is
    ``{"name": "outer"|"bore", "h": W/m²·K, "t_sink": °C}``.  Omitting it falls
    back to the legacy single outer surface built from ``h_conv`` / ``t_ambient``,
    so every caller that predates the bore surface keeps working unchanged.  An
    entry may add ``"facets": "outer"|"bore"`` to act on that surface's facets
    under its own name (a second film, reported separately), and may give a
    whole-machine ``"G_W_per_K"`` (+ ``"symmetry_mult"``) instead of ``h``: the
    film is then G spread over the facets the mesh really has.  ``"envelope":
    {"h", "area_m2"}`` (+ ``"symmetry_mult"``) adds a second film that knows only
    the CONVEX ENVELOPE of the surface (whole-machine m²): the facets carry the
    larger of ``h`` x contour and ``envelope.h`` x envelope, and when the envelope
    is the larger one the surface reports that film and that area
    (``contour_area_m2`` beside it), so the heat identity below still holds.

    ``k_radial_elem`` is the per-element RADIAL conductivity; ``k_elem`` is then
    read as the CIRCUMFERENTIAL one.  Pass ``None`` (the default) for a fully
    isotropic machine and ``k_elem`` is used for both.

    ``slip_r_m`` (2026-09-07) is the sliding-band radius.  Since the gap AIR is
    now a meshed domain of its own (``routes.thermal`` keeps and re-tags it
    instead of dropping it), the rotor is no longer an island floating in a
    hole — it is connected to the stator through real elements carrying the
    Taylor–Couette k_eff.  What is left at the slip radius is a NON-CONFORMING
    interface: the rotor half and the stator half of the sliding band carry
    duplicate nodes there.  Welding them by coordinate would fuse the two sides
    into one body and leave no place to MEASURE the heat crossing the gap, so
    the weld is made side-aware at that radius and the two node sets are joined
    by an explicit TIE instead — a layer of gap air ``SLIP_TIE_FRACTION`` of the
    mechanical clearance thick, on each rotor node's own arc, so the tie is
    thermally transparent (0.1 % of the gap) and the resistance stays where the
    physics is (in the gap elements).  ``gap_heat_W`` is then literally the
    watts crossing that tie.  Pass 0 to keep the old behaviour (weld everything,
    bridge the islands).

    ``coil_mask`` marks the winding elements.  When given, ``coil_boundary_W``
    comes back: the net conductive heat leaving the coil domain, integrated
    facet by facet over its boundary.  With the liner and the wire coating meshed
    there are no coil ISLANDS left to bridge, so the old ``slot_bridge_W`` goes
    to zero and this integral is what replaces it — and, unlike the bridge, it
    is a CHECK rather than a model: in steady state it must equal the copper
    loss put into those same elements.

    ``volume_sinks`` (2026-09-07) are LUMPED linear sinks spread over the
    elements of the named tags — the way a 2-D cross-section models a heat path
    that leaves along the THIRD dimension.  The one that motivated it is the
    shaft: the rotor's end faces and the end windings spin inside a closed
    housing and have nowhere to send their heat, but the shaft comes out through
    the bearings on both sides and the exposed stubs lose heat to the room
    (user 2026-09-07: *"end faces and end windings — only for the shaft,
    everything else spins inside the motor"*).  Each entry is

        ``{"tags": [...], "G_W_per_K": float, "t_sink_c": float,
           "name": str, "symmetry_mult": int}``

    and adds ``∫ g·u·v dV`` to K and ``∫ g·T_sink·v dV`` to f, with

        ``g = G / (V_tags · L · symmetry_mult)``   [W/(K·m³)]

    where ``V_tags`` is the tagged elements' AREA in this (possibly wedge) mesh.
    THE BOOKKEEPING IS THE POINT: ``G_W_per_K`` is a WHOLE-MACHINE conductance —
    it comes from the real shaft's real diameter and its real exposed length, and
    knows nothing about symmetry — while the mesh may be a 1/N wedge carrying
    1/N of the shaft.  Dividing by ``symmetry_mult`` puts the wedge's share on
    the wedge, so ``sinks[i]["heat_removed_W"] × symmetry_mult`` is exactly
    ``G·(t_mean_c − t_sink_c)`` in machine watts and the caller's budget closes
    with the same ``× symmetry_mult`` it applies to every other flow here.  A
    sink whose tags match no element is reported with zero watts rather than
    silently doing nothing.

    Result keys, beyond the field itself: ``surfaces`` (per-surface h, sink,
    area, facet count, ``heat_removed_W`` and ``t_mean_c``), ``sinks`` (per-sink
    ``name``, ``G_W_per_K``, ``t_sink_c``, ``heat_removed_W``, ``t_mean_c``),
    ``gap_heat_W`` (rotor → stator across the slip tie, or across the bridge
    when there is none; positive when the rotor is the hotter side),
    ``q_generated_W`` (∫q dV over the SOLVED sub-mesh) and ``heat_residual_W``.
    ``heat_removed_W`` is the sum of the surfaces AND the sinks — everything
    that actually leaves the model — so the residual stays the solve's own
    closure error.

    ``lumped_nodes`` (2026-09-26) are ONE-TEMPERATURE bodies outside the
    cross-section — a robot joint's housing, the structure its bearings sit in —
    each ``{"name": str, "G_W_per_K": float, "t_sink_c": float,
    "symmetry_mult": int}`` with ``G`` the WHOLE body's film to its own sink.  A
    surface or a volume sink that carries ``"node": name`` has that node's
    temperature as its sink instead of a fixed number, and the node's
    temperature is an UNKNOWN of the same linear system (one extra row and
    column per node), not a value the caller iterates on: a contact conductance
    ~30× the housing's own still-air film makes a lagged sink temperature
    diverge, while the bordered system is exact in one solve.  Result key
    ``nodes``: per-node ``t_c``, ``G_W_per_K``, ``t_sink_c`` and
    ``heat_removed_W`` (wedge watts, the same ``× symmetry_mult`` as every
    other flow); the surfaces and sinks attached to a node report its solved
    temperature as their ``t_sink_c``.

    A SMALL NETWORK of nodes (2026-10-19, the bearing / holder path): a node
    may carry ``"q_W"`` — whole-machine watts generated IN it (a bearing's
    friction) — and ``node_links`` joins nodes to each other, each
    ``{"a": name, "b": name, "G_W_per_K": float, "name": str}`` a
    whole-machine conductance.  A node's own film may then be 0 as long as it
    reaches a film or the mesh through its links (an inner ring has no film of
    its own: it sits between the shaft and the balls); a group of nodes with
    neither is refused, because it has no steady temperature.  The links are
    rows of the same bordered system — still symmetric, still one solve.  Each
    node reports ``q_W``, and ``node_links`` the heat each link carries a → b,
    in the same wedge watts as everything else.  No links and no ``q_W`` is
    the 2026-09-26 behaviour bit for bit.

    ``surfaces[i]["t_mean_c"]`` (2026-09-14) is the AREA-MEAN WALL TEMPERATURE of
    that surface, ∫T dA / A over the facets the film acts on — the surface-side
    twin of the sinks' ``t_mean_c``, and it makes the same identity checkable::

        heat_removed_W == h_conv · area_m2 · (t_mean_c − t_sink_c)

    exactly (both sides come out of the SAME facet integral, so it holds to
    round-off, not to a tolerance), and it is ``None`` on a surface with no
    facets.  It is what a temperature-dependent film has to iterate on: still-air
    natural convection goes as ΔT^(1/4) and the linearised radiation coefficient
    re-linearises about the wall, so the caller re-evaluates h from this number
    and re-solves.  Every mode that predates it keeps a constant h and simply
    ignores it.
    """
    from scipy.sparse.linalg import spsolve
    from skfem import (Basis, BilinearForm, ElementTriP0, ElementTriP1,
                       FacetBasis, Functional, LinearForm, MeshTri)
    from skfem.helpers import dot, grad

    P_m = np.asarray(P_m, float)
    tri = np.asarray(tri, int)
    cell_tags = np.asarray(cell_tags, int)
    k_elem = np.asarray(k_elem, float)
    q_elem = np.asarray(q_elem, float)
    k_rad = (k_elem if k_radial_elem is None
             else np.asarray(k_radial_elem, float))
    if k_rad.shape != k_elem.shape:
        raise ValueError(
            "k_radial_elem must have one value per element (%d), got %d"
            % (k_elem.size, k_rad.size))
    L = max(float(length_m), 1e-9)

    # ── 1. drop the far-field outer-air elements → solid sub-mesh ──────────────
    drop = np.isin(cell_tags, np.asarray(list(drop_tags), int))
    keep = ~drop
    t_keep = tri[:, keep]
    if t_keep.size == 0:
        raise ValueError("no solid elements left after dropping the air domains "
                         "— there is nothing to conduct heat through")
    k_keep = k_elem[keep]
    kr_keep = k_rad[keep]
    q_keep = q_elem[keep]
    tags_keep = cell_tags[keep]
    cm_all = (np.zeros(cell_tags.size, bool) if coil_mask is None
              else np.asarray(coil_mask, bool))
    if cm_all.shape != cell_tags.shape:
        raise ValueError(
            "coil_mask must have one flag per element (%d), got %d"
            % (cell_tags.size, cm_all.size))
    cm_keep = cm_all[keep]

    # remap to the used nodes only
    used = np.unique(t_keep)
    remap = -np.ones(P_m.shape[1], int)
    remap[used] = np.arange(used.size)
    p_sub = P_m[:, used]                       # (2, n)
    t_sub = remap[t_keep]                      # (3, m)

    # WELD coincident nodes.  The EM mesh's sliding band is non-conforming
    # (rotor-side in_band and stator-side out_band carry duplicate nodes at the
    # gap interface); without welding the rotor is a thermally DISCONNECTED island
    # with no path to the cooled housing → singular system → NaN.  Merging nodes
    # that share a position (to ~1 µm) reconnects the gap so heat conducts
    # rotor → air-gap → stator.
    #
    # SIDE-AWARE at the slip radius (2026-09-07).  A blind weld also fuses the
    # two halves of the sliding band into one body, and then there is no surface
    # left at which to ask how much heat crossed the gap — the number the whole
    # rotor-cooling question turns on.  So a node ON the slip circle carries its
    # side (1 = rotor half, 2 = stator half) in the weld key and only welds to
    # its own side; the two sides are joined below by an explicit tie whose flow
    # IS `gap_heat_W`.  Every other node is unaffected (side 0).
    keyc = np.round(p_sub.T * 1e6).astype(np.int64)        # (n, 2) micron grid
    slip_r = max(float(slip_r_m or 0.0), 0.0)
    side = np.zeros(p_sub.shape[1], np.int64)
    if slip_r > 0.0:
        _ec = p_sub[:, t_sub].mean(axis=1)                  # (2, m) centroids
        _rot_el = np.hypot(_ec[0], _ec[1]) < slip_r
        _rn = np.hypot(p_sub[0], p_sub[1])
        _on_slip = np.abs(_rn - slip_r) <= max(1e-9, 1e-4 * slip_r)
        _has_rot = np.zeros(p_sub.shape[1], bool)
        _has_sta = np.zeros(p_sub.shape[1], bool)
        for _i in range(3):
            _has_rot[t_sub[_i][_rot_el]] = True
            _has_sta[t_sub[_i][~_rot_el]] = True
        # A node used by BOTH sides is already conforming there — leave it at 0
        # so it welds normally and the tie simply finds nothing to do.
        side = np.where(_on_slip & _has_rot & ~_has_sta, 1,
                        np.where(_on_slip & _has_sta & ~_has_rot, 2,
                                 0)).astype(np.int64)
    keyc = np.hstack([keyc, side[:, None]])
    _, first, inv = np.unique(keyc, axis=0, return_index=True, return_inverse=True)
    p_weld = p_sub[:, first]                                # welded node coords
    side_w = side[first]                                    # side per welded node
    t_weld = inv[t_sub]                                     # remap elements
    # drop any triangle that collapsed (two welded nodes coincide)
    nondegen = ((t_weld[0] != t_weld[1]) & (t_weld[1] != t_weld[2]) & (t_weld[0] != t_weld[2]))
    t_weld = t_weld[:, nondegen]
    k_keep = k_keep[nondegen]; kr_keep = kr_keep[nondegen]
    q_keep = q_keep[nondegen]; tags_keep = tags_keep[nondegen]
    cm_keep = cm_keep[nondegen]

    mesh = MeshTri(p_weld.copy(), t_weld.copy())
    p_sub = p_weld; t_sub = t_weld
    # MeshTri may reorder elements internally — realign per-element fields to it.
    order = _match_element_order(mesh, t_sub)
    k_ord = k_keep[order]; kr_ord = kr_keep[order]
    q_ord = q_keep[order]; tags_ord = tags_keep[order]
    cm_ord = cm_keep[order]

    basis = Basis(mesh, ElementTriP1())
    p0 = Basis(mesh, ElementTriP0())
    # Element areas, in the MESH's element order — computed once here because
    # three different readers want them: the volume sinks below (to spread a
    # lumped conductance over a domain), ∫q dV at the end, and the rotor's share
    # of it.  Three copies of the same cross product is three chances to have
    # one of them stale after a re-order.
    _pe = mesh.p[:, mesh.t]
    _v1 = _pe[:, 1, :] - _pe[:, 0, :]
    _v2 = _pe[:, 2, :] - _pe[:, 0, :]
    a_elem = 0.5 * np.abs(_v1[0] * _v2[1] - _v1[1] * _v2[0])
    kt_field = p0.interpolate(k_ord)            # circumferential / isotropic
    kr_field = p0.interpolate(kr_ord)           # radial (through-thickness)
    q_field = p0.interpolate(q_ord)

    @BilinearForm
    def conduction(u, v, w):
        """K = k_r·r̂r̂ᵀ + k_t·(I − r̂r̂ᵀ), evaluated in the local (r, θ) frame.

        Written as ``k_t·∇u·∇v + (k_r − k_t)·(∇u·r̂)(∇v·r̂)`` so an isotropic
        element (k_r = k_t) reduces to the scalar form EXACTLY — same code, no
        branch, no chance of the anisotropic path silently drifting.
        """
        x, y = w.x[0], w.x[1]
        r = np.sqrt(np.maximum(x * x + y * y, 1e-24))
        rx, ry = x / r, y / r
        gu, gv = grad(u), grad(v)
        gur = gu[0] * rx + gu[1] * ry
        gvr = gv[0] * rx + gv[1] * ry
        return w["kt"] * dot(gu, gv) + (w["kr"] - w["kt"]) * gur * gvr

    @LinearForm
    def heat_source(v, w):
        return w["q"] * v

    K = conduction.assemble(basis, kt=kt_field, kr=kr_field)
    f = heat_source.assemble(basis, q=q_field)

    # ── 2. Robin (convection) BCs, one FacetBasis per cooled surface ───────────
    bnd = mesh.boundary_facets()
    cut_sel = np.array([], int)
    fnodes = mesh.facets[:, bnd]                          # (2, n_bnd)
    r_node = np.hypot(mesh.p[0], mesh.p[1])
    r_fmax = r_node[fnodes].max(axis=0)                   # outer end of each facet
    r_fmin = r_node[fnodes].min(axis=0)

    # OUTER: the housing ring.  Same rule as before (r > 0.9·r_housing on the
    # facet midpoint), with the same fallback to "whatever is outermost" for a
    # cross-section whose housing radius the caller could not name.
    fmid_r = 0.5 * (r_fmax + r_fmin)
    outer_sel = bnd[fmid_r > 0.9 * float(r_housing_m)]
    if outer_sel.size == 0:
        outer_sel = bnd[fmid_r > 0.9 * fmid_r.max()] if bnd.size else bnd
    # …MINUS the two radial CUT lines of a symmetry wedge (2026-09-09).  Their
    # outer 10 % passed the midpoint rule, so on the G2's 90° quarter the yoke
    # at both cuts was pinned at the coolant temperature and the two edge slots
    # ran 3 K cooler than the four between them — a boundary condition, not a
    # machine (user: "the unevenness worries me, check the boundary conditions").
    # A cut is a symmetry plane: adiabatic, nothing crosses it.  The housing's
    # own groove walls are radial too but sit INSIDE the angular span, so they
    # keep their film — see ``wedge_cut_facets``.
    cut_sel = wedge_cut_facets(mesh, bnd)
    if cut_sel.size:
        outer_sel = np.setdiff1d(outer_sel, cut_sel)
    # …and a ROTATIONAL period is not a mirror (2026-12-21).  The wedge is one of
    # N identical turns of the machine, so the field leaving one cut enters the
    # next sector through the other: T(end cut) = T(start cut) turned by the
    # wedge angle, with the heat flowing through.  An adiabatic cut is exact only
    # for a source that is mirror-symmetric about the cut; a 24s/20p quarter
    # (6 slots, 5 poles) is not, and its stored map stepped 2.4 K at every seam
    # of the full ring (owner: «сшивка идёт кусками»).  The pairs come off the
    # mesh: only when every node of one cut turns onto a node of the other is the
    # wedge tied; otherwise the cuts stay adiabatic as before.  For a mirror-
    # symmetric source both conditions give the same field.
    per_slave, per_master = wedge_periodic_pairs(mesh, cut_sel, side_w)
    # …and the two duplicated rings of the SLIP line.  Both are mesh boundaries; where the slip radius lies above 0.9 of the housing
    # radius (a thin-walled machine) they passed the radial band and the contour walk started from them, so the external film also
    # cooled the internal gap faces (Astra audit 2026-11-21, F01: 288 cooled facets instead of 96, -6.3 K on a probe).  A slip facet
    # is an internal interface: it never carries an external film.
    slip_sel = bnd[(side_w[fnodes[0]] > 0) & (side_w[fnodes[1]] > 0)] if slip_r > 0.0 else np.array([], int)
    if slip_sel.size:
        outer_sel = np.setdiff1d(outer_sel, slip_sel)
    # …and the WHOLE outer contour, notch walls down to the bottom (owner 2026-11-04:
    # «вода омывает весь контур статора»).  The midpoint rule alone cut the notch
    # walls at 0.9 R and depended on the mesh: a long facet whose midpoint fell below
    # the radius dropped out, so one stator was cooled through 0.0270 m² on the sine
    # mesh and 0.0205 m² on the PWM mesh, and the real contour is 0.0392 m².
    outer_sel = outer_contour_facets(mesh, bnd, outer_sel, cut_sel, exclude=slip_sel)
    # OUTER_OD (2026-11-03): only the facets lying ON the OD circle — the iron
    # arcs a sleeve pressed on the stator touches.  The notch walls and the
    # OD corner fillets are left out (they touch nothing).  Both ends within
    # 2e-4·R of the circle: the OD is a 256-gon whose chord sagitta is
    # 7.5e-5·R, so a node the mesher inserts mid-chord still qualifies.  Used
    # only by a surface that asks for it (``"facets": "outer_od"``); "outer"
    # is the whole contour above.
    _r_od = float(r_housing_m)
    od_sel = (outer_sel[(r_fmin[np.searchsorted(bnd, outer_sel)]
                         >= _r_od * (1.0 - 2e-4))]
              if (outer_sel.size and _r_od > 0.0) else np.array([], int))

    # BORE: the innermost CLOSED boundary of the solid mesh.  Selected by node
    # radius rather than by tag on purpose — it is the shaft bore when the shaft
    # is a tube, the rotor inner radius when the shaft is excluded from the
    # model, and neither of those is a domain the mesher labels.  Only facets
    # whose BOTH ends sit on that radius qualify, which is what keeps the two
    # radial cut lines of a symmetry wedge out of the set.
    r_inner = float(r_fmax.min()) if bnd.size else 0.0
    bore_sel = np.array([], int)
    if r_inner > max(1e-5, 0.02 * float(r_housing_m)):
        bore_mask = (r_fmax <= r_inner * 1.02 + 1e-6)
        bore_sel = bnd[bore_mask]
        bore_sel = np.setdiff1d(bore_sel, outer_sel)
        # The 2 % band is 1 mm on a 50 mm bore — one mesh cell — so the FIRST
        # radial facet of each cut line sat inside it and carried the bore film
        # too: ~0.5 W per cut on the G2, which is exactly the 2 K hump with
        # cool edges the rotor showed across its quarter after the housing cut
        # was fixed (user 2026-09-09: "the rotor still has the same
        # unevenness").  A cut is adiabatic on every film.
        if cut_sel.size:
            bore_sel = np.setdiff1d(bore_sel, cut_sel)
    else:
        r_inner = 0.0                       # solid to the axis: there is no bore

    # ── the LUMPED NODES (2026-09-26) — see the docstring.  Registered before the
    # films and sinks that attach to them; each keeps the coupling column its
    # entries build (``∫h·φ dA`` / ``∫g·φ dV``) and the diagonal they add.
    n_dof = int(mesh.p.shape[1])
    node_spec: List[Dict[str, Any]] = []
    node_idx: Dict[str, int] = {}
    _linked = set()
    for _lk in list(node_links or ()):
        _linked.add(str(_lk.get("a")))
        _linked.add(str(_lk.get("b")))
    for _nd in list(lumped_nodes or ()):
        _nm = str(_nd.get("name", "node"))
        _g = float(_nd.get("G_W_per_K", 0.0) or 0.0)
        if (not np.isfinite(_g)) or _g < 0.0 or (_g == 0.0 and _nm not in _linked):
            raise ValueError(
                "lumped node %r has no film to its sink (G = %r W/K): a body "
                "that cannot lose heat has no steady temperature" % (_nm, _g))
        _q = float(_nd.get("q_W", 0.0) or 0.0)
        if not np.isfinite(_q):
            raise ValueError("lumped node %r has a non-finite source q_W = %r"
                             % (_nm, _q))
        node_idx[_nm] = len(node_spec)
        node_spec.append({"name": _nm, "G_W_per_K": _g, "q_W": _q,
                          "t_sink": float(_nd.get("t_sink_c", t_ambient)),
                          "symmetry_mult": max(int(_nd.get("symmetry_mult", 1)
                                                   or 1), 1),
                          "col": np.zeros(n_dof), "diag": 0.0, "fed_by": []})
    link_spec: List[Dict[str, Any]] = []
    for _lk in list(node_links or ()):
        _a, _b = str(_lk.get("a")), str(_lk.get("b"))
        _gl = float(_lk.get("G_W_per_K", 0.0) or 0.0)
        if _a not in node_idx or _b not in node_idx or _a == _b:
            raise ValueError("node link %r joins %r and %r, which are not two "
                             "distinct lumped nodes" % (_lk.get("name"), _a, _b))
        if not (np.isfinite(_gl) and _gl > 0.0):
            raise ValueError("node link %r has no conductance (G = %r W/K)"
                             % (_lk.get("name"), _gl))
        _sa = node_spec[node_idx[_a]]["symmetry_mult"]
        if _sa != node_spec[node_idx[_b]]["symmetry_mult"]:
            raise ValueError("node link %r joins nodes with different "
                             "symmetry_mult" % (_lk.get("name"),))
        link_spec.append({"name": str(_lk.get("name") or "%s-%s" % (_a, _b)),
                          "a": node_idx[_a], "b": node_idx[_b], "G": _gl,
                          "symmetry_mult": _sa})

    def _node_of(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        nm = entry.get("node")
        if nm is None:
            return None
        if str(nm) not in node_idx:
            raise ValueError("%r is attached to lumped node %r, which is not "
                             "in lumped_nodes" % (entry.get("name"), nm))
        return node_spec[node_idx[str(nm)]]

    spec: List[Dict[str, Any]] = list(surfaces or [
        {"name": "outer", "h": float(h_conv), "t_sink": float(t_ambient)}])
    facet_sets = {"outer": outer_sel, "bore": bore_sel, "outer_od": od_sel}

    active: List[Dict[str, Any]] = []
    for s in spec:
        name = str(s.get("name", "outer"))
        h = float(s.get("h", 0.0) or 0.0)
        ts = float(s.get("t_sink", t_ambient))
        # ``facets`` (2026-10-11) lets a second named film act on the SAME
        # facets as "outer" / "bore" and be reported on its own (the housed
        # frame's end caps, which sit at the housing temperature).
        fset = facet_sets.get(str(s.get("facets") or name), np.array([], int))
        if s.get("G_W_per_K") is not None and fset.size:
            # A whole-machine conductance spread over the facets this mesh
            # really has (grooves, a wedge): h = G / (A_facets · L · sym).
            _fb0 = FacetBasis(mesh, ElementTriP1(), facets=fset)
            _a_pm = float(np.sum(_fb0.dx))
            _sym_s = max(int(s.get("symmetry_mult", 1) or 1), 1)
            h = (float(s["G_W_per_K"]) / (_a_pm * L * _sym_s)
                 if _a_pm > 0.0 else 0.0)
        # A film of the convex envelope (still air, radiation): a notch wall adds
        # facets but no room to give heat to, so h·A is the envelope's.
        _env = s.get("envelope")
        _env_out: Optional[Dict[str, float]] = None
        if _env is not None and fset.size:
            _a_fac = float(np.sum(FacetBasis(mesh, ElementTriP1(), facets=fset).dx)) * L
            _a_env = float(_env["area_m2"]) / max(int(s.get("symmetry_mult", 1) or 1), 1)
            _g_env = float(_env["h"]) * _a_env
            if _a_fac > 0.0 and _g_env > h * _a_fac:
                h = _g_env / _a_fac
                _env_out = {"h": float(_env["h"]), "area": _a_env}
        if h <= 0.0 or fset.size == 0:
            active.append({"name": name, "h": h, "t_sink": ts, "facets": fset,
                           "basis": None})
            continue
        fb = FacetBasis(mesh, ElementTriP1(), facets=fset)
        _nd = _node_of(s)
        robin, robin_rhs = _robin_forms(h, 1.0 if _nd is not None else ts)
        K = K + robin.assemble(fb)
        if _nd is None:
            f = f + robin_rhs.assemble(fb)
        else:
            _c = np.asarray(robin_rhs.assemble(fb), float)
            _nd["col"] = _nd["col"] + _c
            _nd["diag"] += float(_c.sum())
            _nd["fed_by"].append(name)
        active.append({"name": name, "h": h, "t_sink": ts, "facets": fset,
                       "basis": fb, "envelope": _env_out,
                       "node": (None if _nd is None else _nd["name"])})

    # ── 2a'. VOLUME SINKS: a heat path that leaves along the third dimension ──
    # See the docstring.  A lumped G [W/K] between the mean temperature of a set
    # of domains and a sink, spread UNIFORMLY over those elements as a mass-type
    # form — which is what "lumped" means: the model has no information about
    # WHERE inside the shaft the axial heat leaves from, and inventing a
    # distribution would be exactly the guesswork this codebase refuses
    # elsewhere.  The sink is linear in T, so it goes into K (not into f alone)
    # and the fixed point is solved, not iterated.
    sinks_active: List[Dict[str, Any]] = []
    for s in list(volume_sinks or ()):
        name = str(s.get("name", "sink"))
        g_tot = float(s.get("G_W_per_K", 0.0) or 0.0)
        ts = float(s.get("t_sink_c", t_ambient))
        sym_s = max(int(s.get("symmetry_mult", 1) or 1), 1)
        want = np.asarray(list(s.get("tags") or ()), int)
        mask = np.isin(tags_ord, want) if want.size else np.zeros(tags_ord.size, bool)
        # ``r_range_m`` (2026-09-21) narrows the sink to the elements whose
        # CENTROID radius lies in [r_min, r_max).  One thing needed it: the open
        # frame's gap through-flow, where the same air-gap domain carries two
        # streams — the rotor half of the clearance and the stator half, split
        # at the slip radius — and each has to be reported on its own side of
        # the machine's heat budget or neither the rotor nor the stator split
        # closes.  Tags alone cannot say that: the two halves are one domain.
        _rr = s.get("r_range_m")
        if _rr is not None and mask.any():
            _r0 = float(_rr[0] if _rr[0] is not None else 0.0)
            _r1 = float(_rr[1] if _rr[1] is not None else np.inf)
            _rc = np.hypot(p_sub[0][t_sub].mean(axis=0),
                           p_sub[1][t_sub].mean(axis=0))
            mask = mask & (_rc >= _r0) & (_rc < _r1)
        a_tags = float(a_elem[mask].sum()) if mask.any() else 0.0
        if g_tot <= 0.0 or a_tags <= 0.0:
            sinks_active.append({"name": name, "G_W_per_K": g_tot, "t_sink": ts,
                                 "mask": mask, "g": 0.0, "area": a_tags,
                                 "symmetry_mult": sym_s})
            continue
        # g·(A_tags·L·sym) = G  →  the WEDGE carries G/sym, which is its share.
        g_vol = g_tot / (a_tags * L * sym_s)
        g_elem = np.where(mask, g_vol, 0.0)
        _nd = _node_of(s)
        mass, mass_rhs = _volume_sink_forms(1.0 if _nd is not None else ts)
        g_field = p0.interpolate(g_elem)
        K = K + mass.assemble(basis, g=g_field)
        if _nd is None:
            f = f + mass_rhs.assemble(basis, g=g_field)
        else:
            _c = np.asarray(mass_rhs.assemble(basis, g=g_field), float)
            _nd["col"] = _nd["col"] + _c
            _nd["diag"] += float(_c.sum())
            _nd["fed_by"].append(name)
        sinks_active.append({"name": name, "G_W_per_K": g_tot, "t_sink": ts,
                             "mask": mask, "g": g_vol, "area": a_tags,
                             "symmetry_mult": sym_s,
                             "node": None if _nd is None else _nd["name"]})
    K = K.tolil()

    if not (any(a["basis"] is not None for a in active)
            or any(s["g"] > 0.0 for s in sinks_active)):
        # (A lumped node is only ever reached THROUGH a film or a sink, so a
        # machine cooled only through one still passes this test above.)
        raise ValueError(
            "no cooled surface reached the conduction solve: with every "
            "boundary adiabatic the steady problem has no solution (the machine "
            "would heat up for ever).  Cool the housing (cooling_mode) or the "
            "bore (bore_mode).")

    # ── 2b. GAP BRIDGE: with the air dropped, the rotor (and any air-gapped
    # magnets) become DISCONNECTED islands with no path to the cooled housing.
    # Reconnect every island to the main (housing) component by lumped conduction
    # across the gap: link each island boundary node to the nearest main-component
    # node, the links of each island summing to ~ k_gap·(2π r_gap)/gap_thickness.
    from scipy.sparse import coo_matrix as _coo
    from scipy.sparse.csgraph import connected_components as _cc
    from scipy.spatial import cKDTree as _KDTree

    n_nodes = p_sub.shape[1]
    edges = np.hstack([t_sub[[0, 1]], t_sub[[1, 2]], t_sub[[2, 0]]])      # (2, 3m)

    # ── 2a. the SLIP-LINE TIE ────────────────────────────────────────────────
    # The one interface the mesh genuinely does not close: the rotor half and
    # the stator half of the sliding band meet at `slip_r` with duplicate nodes.
    # Tie them pairwise.  The tie is a measurement surface first and a
    # connection second: `gap_heat_W` is the sum of what flows through these
    # links, which is what the rotor's heat split (gap vs bore) is read off.  It
    # stands IN SERIES with the meshed gap air, so it must have no resistance of
    # its own: its layer is SLIP_TIE_FRACTION of the mechanical clearance.  Until
    # 2026-12-23 it was a fixed 0.1 mm of gap air, which is +15 % on a 0.65 mm
    # gap and +40 % on a 0.25 mm one: the rotor and the magnets came out hotter
    # than the gap makes them.
    #
    # Each rotor node carries ITS OWN arc, half of every rotor-side slip facet
    # it ends, so the tie of a 1/N wedge is the full ring's tie on that wedge.
    # (The full circle spread over the wedge's nodes made the same tie N times
    # stiffer there, and a quarter did not agree with its own ring.)
    tie_a: List[int] = []
    tie_b: List[int] = []
    tie_g: List[float] = []
    if slip_r > 0.0:
        rot_n = np.where(side_w == 1)[0]
        sta_n = np.where(side_w == 2)[0]
        if rot_n.size and sta_n.size:
            _tt = _KDTree(p_sub[:, sta_n].T)
            _, _j = _tt.query(p_sub[:, rot_n].T)
            _sf = mesh.facets[:, slip_sel]
            _sf = _sf[:, (side_w[_sf[0]] == 1) & (side_w[_sf[1]] == 1)]
            _half = 0.5 * np.hypot(p_sub[0, _sf[0]] - p_sub[0, _sf[1]],
                                   p_sub[1, _sf[0]] - p_sub[1, _sf[1]])
            arc = np.zeros(n_nodes)
            np.add.at(arc, _sf[0], _half)
            np.add.at(arc, _sf[1], _half)
            _layer = SLIP_TIE_FRACTION * max(
                float(stator_inner_m) - float(rotor_outer_m), 1e-5)
            _g_arc = max(float(gap_k), 1e-9) / _layer            # W/(m2.K)
            for _i, _a in enumerate(rot_n):
                if arc[_a] <= 0.0:
                    continue                 # a node that ends no slip facet
                _b = int(sta_n[int(_j[_i])])
                tie_a.append(int(_a)); tie_b.append(_b)
                tie_g.append(float(_g_arc * arc[_a]))
    if tie_a:
        # Scalar loop, not fancy indexing: several rotor nodes can share one
        # nearest stator node, and `K[rows, cols] += v` on a duplicated index
        # applies the value ONCE — which would silently drop most of the tie.
        for _a, _b, _g in zip(tie_a, tie_b, tie_g):
            K[_a, _a] += _g; K[_b, _b] += _g
            K[_a, _b] -= _g; K[_b, _a] -= _g
        _ta = np.asarray(tie_a, int); _tb = np.asarray(tie_b, int)
        # The tie is a real connection, so the island search must see it — or
        # the rotor is reported as a floating island and bridged a SECOND time.
        edges = np.hstack([edges, np.vstack([_ta, _tb])])
    if per_slave.size:
        # the periodic tie joins the two cuts: one body, not two islands
        edges = np.hstack([edges, np.vstack([per_slave, per_master])])

    adj = _coo((np.ones(edges.shape[1]), (edges[0], edges[1])), shape=(n_nodes, n_nodes))
    n_comp, labels = _cc(adj + adj.T, directed=False)
    bnodes = np.unique(mesh.facets[:, outer_sel]) if outer_sel.size else np.array([], int)
    main_lbl = int(np.bincount(labels[bnodes]).argmax()) if bnodes.size else int(np.bincount(labels).argmax())
    all_bnd = np.unique(mesh.facets[:, mesh.boundary_facets()])
    # The gap the bridge spans is the MECHANICAL clearance: stator bore minus the
    # rotor's true outside diameter, sleeve included.  Reading it off the iron OD
    # (what this used to get) over-reads the gap by the sleeve thickness, and the
    # bridge conductance is inversely proportional to it.
    gap_d = max(float(stator_inner_m) - float(rotor_outer_m), 1e-5)
    n_bridge = 0
    link_a: List[int] = []
    link_b: List[int] = []
    link_g: List[float] = []
    link_rotor: List[bool] = []          # True = a rotor-side (gap) link
    n_isl_rotor = n_isl_stator = 0
    if n_comp > 1:
        main_nodes = np.where(labels == main_lbl)[0]
        tree = _KDTree(p_sub[:, main_nodes].T)
        bset = set(all_bnd.tolist())
        # Boundary facet lengths, for the perimeter of a stator-side island.
        _bf = mesh.facets[:, mesh.boundary_facets()]
        _bl = np.hypot(p_sub[0, _bf[0]] - p_sub[0, _bf[1]],
                       p_sub[1, _bf[0]] - p_sub[1, _bf[1]])
        for c in range(n_comp):
            if c == main_lbl:
                continue
            cn = np.where(labels == c)[0]
            cb = np.array([x for x in cn if x in bset], int)
            if cb.size == 0:
                cb = cn
            _, idx = tree.query(p_sub[:, cb].T)
            r_c = float(np.hypot(p_sub[0, cb], p_sub[1, cb]).mean())
            # WHICH side of the gap is this island on?  Dropping the air leaves
            # TWO kinds of island: the rotor (with its magnets, sleeve and shaft)
            # — separated from the stator by the mechanical gap — and every COIL
            # block, separated from the tooth walls by the slot air and the
            # liner the EM mesh does not draw.  They used to get the same bridge
            # (gap air over the gap width), so a winding sat on a 0.6 mm film of
            # air instead of its 0.25 mm liner, and the coils' 3 kW were summed
            # into "heat crossing the gap" (measured 2026-09-07: 3.3 kW reported
            # for a rotor that makes 0.77 kW).  A stator-side island is bridged
            # through the LINER over its own perimeter; only rotor-side links
            # count as gap heat.
            rotor_side = r_c < float(stator_inner_m)
            if rotor_side:
                n_isl_rotor += 1
                g_total = float(gap_k) * (2.0 * np.pi * max(r_c, 1e-4)) / gap_d
            else:
                n_isl_stator += 1
                _cs = set(cn.tolist())
                _in = np.array([(int(a) in _cs) and (int(b) in _cs)
                                for a, b in zip(_bf[0], _bf[1])], bool)
                perim = float(_bl[_in].sum()) if _in.any() else 2.0 * np.pi * r_c
                g_total = float(slot_ins_k) * max(perim, 1e-6) / max(float(slot_ins_d_m), 1e-6)
            g_link = g_total / cb.size
            for j, a in enumerate(cb):
                a = int(a); b = int(main_nodes[int(idx[j])])
                K[a, a] += g_link; K[b, b] += g_link
                K[a, b] -= g_link; K[b, a] -= g_link
                link_a.append(a); link_b.append(b); link_g.append(g_link)
                link_rotor.append(rotor_side)
            n_bridge += int(cb.size)

    # ── 3. solve  K · T = f  (Robin BC makes K SPD, no Dirichlet needed) ───────
    # Each lumped node borders K with its coupling column and closes its own
    # row on its film:  −cᵀ·T + (Σc + G/(sym·L))·T_node = G/(sym·L)·T_sink,
    # per metre of stack like every other row here.  Symmetric, and SPD
    # whenever the node's film is > 0 (checked when it was registered).
    t_node = np.zeros(len(node_spec))
    if node_spec:
        from scipy.sparse import bmat as _bmat, csr_matrix as _csr
        # Every group of linked nodes must reach a film or the mesh.
        _grp = list(range(len(node_spec)))

        def _root(i: int) -> int:
            while _grp[i] != i:
                _grp[i] = _grp[_grp[i]]
                i = _grp[i]
            return i
        for _lk in link_spec:
            _grp[_root(_lk["a"])] = _root(_lk["b"])
        _anchored = {_root(i) for i, nd in enumerate(node_spec)
                     if nd["G_W_per_K"] > 0.0 or nd["fed_by"]}
        _float = [nd["name"] for i, nd in enumerate(node_spec)
                  if _root(i) not in _anchored]
        if _float:
            raise ValueError(
                "lumped node(s) %s reach neither a film nor the mesh: they "
                "have no steady temperature" % ", ".join(map(repr, _float)))
        _cols = np.column_stack([nd["col"] for nd in node_spec])
        _gpl = np.array([nd["G_W_per_K"] / (nd["symmetry_mult"] * L)
                         for nd in node_spec])
        _Dd = np.diag([nd["diag"] for nd in node_spec]) + np.diag(_gpl)
        for _lk in link_spec:
            _gpl_l = _lk["G"] / (_lk["symmetry_mult"] * L)
            _ia, _ib = _lk["a"], _lk["b"]
            _Dd[_ia, _ia] += _gpl_l
            _Dd[_ib, _ib] += _gpl_l
            _Dd[_ia, _ib] -= _gpl_l
            _Dd[_ib, _ia] -= _gpl_l
        _D = _csr(_Dd)
        _C = _csr(-_cols)
        K_aug = _bmat([[K.tocsr(), _C], [_C.T, _D]], format="csr")
        _qpl = np.array([nd["q_W"] / (nd["symmetry_mult"] * L)
                         for nd in node_spec])
        f_aug = np.concatenate([np.asarray(f, float),
                                _gpl * np.array([nd["t_sink"]
                                                 for nd in node_spec])
                                + _qpl])
        T_full = _solve_tied(K_aug, f_aug, per_slave, per_master, spsolve)
        T = T_full[:n_dof]
        t_node = T_full[n_dof:]
        for _j, nd in enumerate(node_spec):
            for a in active:
                if a.get("node") == nd["name"]:
                    a["t_sink"] = float(t_node[_j])
            for s_ in sinks_active:
                if s_.get("node") == nd["name"]:
                    s_["t_sink"] = float(t_node[_j])
    else:
        T = _solve_tied(K.tocsr(), f, per_slave, per_master, spsolve)
    # NO ANSWER IS REFUSED, NOT FILLED IN (2026-12-24).  A part that no conduction
    # path joins to a cooled surface has no steady temperature, and one loss that is
    # not a number spoils the whole map: the solve returns no number, or an absurd
    # one.  Until then such points were set to the ambient temperature, so a machine
    # without an answer read as a cold one.
    n_bad = int((~(np.abs(T) < 1e5)).sum())
    if n_bad:
        raise ValueError(
            "%d of %d temperature points of this cross-section have no steady "
            "temperature: a part of it is not joined to any cooled surface, or a "
            "loss or a conductivity in it is not a number.  No temperatures are "
            "given." % (n_bad, T.size))

    # ── 4. per-element heat flux  q = -K ∇T  (the same tensor as the form) ─────
    gradT = basis.interpolate(T).grad            # (2, n_elem, n_qp)
    gT = gradT.mean(axis=2)                       # element-mean gradient (2, m)
    cx = mesh.p[0][mesh.t].mean(axis=0)
    cy = mesh.p[1][mesh.t].mean(axis=0)
    cr = np.sqrt(np.maximum(cx * cx + cy * cy, 1e-24))
    rx, ry = cx / cr, cy / cr
    g_r = gT[0] * rx + gT[1] * ry                 # radial component of ∇T
    flux = -(k_ord[None, :] * gT
             + (kr_ord - k_ord)[None, :] * g_r[None, :] * np.vstack([rx, ry]))
    flux = np.nan_to_num(flux)                    # (2, m)  [W/m²]
    flux_mag = np.hypot(flux[0], flux[1])
    # |∇T| per element [K/m] — WHERE the temperature drops fastest is where the
    # heat path is worst (user 2026-09-07: "a temperature-gradient chart, to
    # understand where the worst spots for heat transfer are").  The flux says how
    # much heat passes; the gradient says how much it costs in kelvin per metre
    # to pass it — the liner, the enamel, the gap and the sleeve light up here.
    grad_mag = np.nan_to_num(np.hypot(gT[0], gT[1]))

    # ── 5. the heat budget ────────────────────────────────────────────────────
    # Everything above is per METRE of stack (both K and f scale with the depth),
    # so the flows are multiplied by `length_m` exactly once, here.
    @Functional
    def _facet_area(w):
        return 1.0 + 0.0 * w.x[0]

    @Functional
    def _facet_temp(w):
        return w["T"]

    surf_out: List[Dict[str, Any]] = []
    total_removed = 0.0
    for a in active:
        fb = a["basis"]
        if fb is None:
            surf_out.append({"name": a["name"], "h_conv": a["h"],
                             "t_sink_c": a["t_sink"], "area_m2": 0.0,
                             "heat_removed_W": 0.0, "t_mean_c": None,
                             "n_facets": 0})
            continue
        area_pm = float(_facet_area.assemble(fb))                  # m²/m
        t_int = float(_facet_temp.assemble(fb, T=fb.interpolate(T)))
        p_surf = a["h"] * (t_int - a["t_sink"] * area_pm) * L      # W
        total_removed += p_surf
        # The surface's AREA-MEAN WALL TEMPERATURE — ∫T dA / A over the same
        # facets the film acts on, from the same integral the watts come from, so
        # `heat_removed_W == h · area_m2 · (t_mean_c − t_sink_c)` is an identity
        # and not a reconciliation.  Two things need it (2026-09-14): the payload
        # can be CHECKED rather than trusted, the way the volume sinks below have
        # been checkable since they were written; and a film whose coefficient
        # depends on the wall temperature — still air, where h ∝ ΔT^(1/4) and
        # radiation re-linearises about the wall — has something to iterate on.
        # Before this the caller could only guess the wall from the global T_max,
        # which on a machine whose heat leaves through its mount is tens of
        # kelvin wrong and biased the expensive way (too hot, so too cooled).
        surf_out.append({"name": a["name"], "h_conv": a["h"],
                         "t_sink_c": a["t_sink"],
                         "area_m2": area_pm * L,
                         "heat_removed_W": p_surf,
                         "t_mean_c": (t_int / area_pm if area_pm > 0.0
                                      else None),
                         "n_facets": int(a["facets"].size)})
        if a.get("envelope"):
            surf_out[-1].update(h_conv=a["envelope"]["h"],
                                area_m2=a["envelope"]["area"],
                                contour_area_m2=area_pm * L)

    # The volume sinks, measured the same way and in the same (wedge) watts.
    # ∫T dA over a P1 field is exact as area × the vertex mean, so the sink's
    # heat needs no quadrature of its own:  P = g·(∫T dA − T_sink·A)·L, and with
    # g = G/(A·L·sym) that is G·(T_mean − T_sink)/sym exactly.  Reporting
    # `t_mean_c` beside it is what makes that identity CHECKABLE from the
    # payload instead of trusted.
    sink_out: List[Dict[str, Any]] = []
    for s in sinks_active:
        m = s["mask"]
        if not m.any() or s["area"] <= 0.0:
            sink_out.append({"name": s["name"], "G_W_per_K": s["G_W_per_K"],
                             "t_sink_c": s["t_sink"], "heat_removed_W": 0.0,
                             "t_mean_c": None, "n_elements": 0,
                             "symmetry_mult": s["symmetry_mult"]})
            continue
        t_int = float((a_elem[m] * T[mesh.t[:, m]].mean(axis=0)).sum())
        t_mean = t_int / s["area"]
        p_sink = s["g"] * (t_int - s["t_sink"] * s["area"]) * L
        total_removed += p_sink
        sink_out.append({"name": s["name"], "G_W_per_K": s["G_W_per_K"],
                         "t_sink_c": s["t_sink"], "heat_removed_W": p_sink,
                         "t_mean_c": t_mean, "n_elements": int(m.sum()),
                         "symmetry_mult": s["symmetry_mult"]})

    # Heat crossing the gap bridge, rotor(island) → stator(main).  Internal to
    # the system, so it does NOT appear in the global balance — it is the number
    # that says how the rotor's own heat splits between the gap and the bore.
    gap_w = 0.0
    slot_w = 0.0
    if link_g:
        la = np.asarray(link_a, int); lb = np.asarray(link_b, int)
        lg = np.asarray(link_g, float); lr = np.asarray(link_rotor, bool)
        _flow = lg * (T[la] - T[lb]) * L
        gap_w = float(_flow[lr].sum())            # rotor → stator across the gap
        slot_w = float(_flow[~lr].sum())          # coil → tooth through the liner
    # With the gap air meshed there are no rotor islands to bridge, and the heat
    # crossing the gap is what crosses the slip tie.  The tie WINS over the
    # bridge number rather than being added to it — they are two models of the
    # same interface and only one of them ran.
    tie_w = 0.0
    if tie_a:
        _tg = np.asarray(tie_g, float)
        tie_w = float((_tg * (T[_ta] - T[_tb])).sum() * L)
        gap_w = tie_w

    # COIL → SLOT: the net conductive heat leaving the winding elements, walked
    # facet by facet round their boundary.  It replaces `slot_bridge_W`, which
    # measured a lumped link that no longer exists once the liner and the slot
    # fill are meshed — and it is a CHECK, not a model: in steady state it must
    # come back equal to the copper loss deposited in those same elements.
    coil_w = (_domain_boundary_flux(mesh.p, mesh.t, flux, cm_ord) * L
              if cm_ord.any() else 0.0)

    # ∫q dV over the SOLVED sub-mesh — the heat that actually went in, measured
    # on the same elements the solve used rather than trusted from upstream.
    # (`a_elem` was built up beside the bases — see the note there.)
    q_gen = float(np.sum(q_ord * a_elem)) * L
    if heat_by_tag_capture is not None:
        heat_by_tag_capture.clear()
        for tag in np.unique(tags_ord):
            mask = tags_ord == tag
            heat_by_tag_capture[int(tag)] = float(np.sum((q_ord * a_elem)[mask])) * L
    # ...and the ROTOR SIDE's share of it.  Steady state fixes the rest: every
    # watt made inside the slip radius leaves either across the gap or through
    # the bore, so `q_rotor_W` is what `gap_heat_W + bore` has to add up to and
    # the only way to check the tie is measuring something and not just
    # reporting it.
    q_rotor = 0.0
    if slip_r > 0.0:
        _cr = np.hypot(mesh.p[0][mesh.t].mean(axis=0),
                       mesh.p[1][mesh.t].mean(axis=0))
        q_rotor = float(np.sum((q_ord * a_elem)[_cr < slip_r])) * L

    return {
        "vertices": p_sub.T.tolist(),             # (n, 2) metres
        "triangles": t_sub.T.tolist(),            # (m, 3)
        "cell_tags": tags_ord.tolist(),
        "T_node": T.tolist(),                     # (n,) °C
        "flux_elem": flux.T.tolist(),             # (m, 2) W/m²
        "flux_mag_elem": flux_mag.tolist(),
        "grad_mag_elem": grad_mag.tolist(),       # (m,) K/m
        "T_min": float(T.min()), "T_max": float(T.max()),
        "n_housing_facets": int(outer_sel.size),
        "n_bore_facets": int(bore_sel.size),
        # the wedge's cut facets, kept OUT of every film — 0 on a full disk
        # (2026-09-09); tied periodically when their nodes pair up (2026-12-21)
        "n_cut_facets": int(cut_sel.size),
        "cut_condition": (None if not cut_sel.size
                          else "periodic" if per_slave.size else "adiabatic"),
        "n_periodic_pairs": int(per_slave.size),
        "r_bore_m": float(r_inner),
        "n_bridge_links": int(n_bridge),
        "n_islands_rotor": int(n_isl_rotor),
        "n_islands_stator": int(n_isl_stator),
        "slot_bridge_W": slot_w,
        "n_slip_ties": int(len(tie_a)),
        "slip_tie_W": float(tie_w),
        "coil_boundary_W": float(coil_w),
        "n_nonfinite": 0,                 # anything else is refused above
        "surfaces": surf_out,
        "sinks": sink_out,
        # The lumped nodes (2026-09-26): what each one hands its OWN sink, in
        # the same wedge watts as the films and sinks that feed it.  With a
        # source (``q_W``) or links (2026-10-19) that is what reaches it plus
        # what it makes, less what its links carry on to other nodes.
        "nodes": [{"name": nd["name"], "t_c": float(t_node[_j]),
                   "G_W_per_K": nd["G_W_per_K"], "t_sink_c": nd["t_sink"],
                   "heat_removed_W": (nd["G_W_per_K"] / nd["symmetry_mult"]
                                      * (float(t_node[_j]) - nd["t_sink"])),
                   "q_W": nd["q_W"] / nd["symmetry_mult"],
                   "fed_by": list(nd["fed_by"]),
                   "symmetry_mult": nd["symmetry_mult"]}
                  for _j, nd in enumerate(node_spec)],
        "node_links": [{"name": lk["name"],
                        "a": node_spec[lk["a"]]["name"],
                        "b": node_spec[lk["b"]]["name"],
                        "G_W_per_K": lk["G"],
                        "heat_W": lk["G"] / lk["symmetry_mult"] * float(
                            t_node[lk["a"]] - t_node[lk["b"]]),
                        "symmetry_mult": lk["symmetry_mult"]}
                       for lk in link_spec],
        "gap_heat_W": gap_w,
        "q_generated_W": q_gen,
        "q_rotor_W": q_rotor,
        "heat_removed_W": total_removed,
        "heat_residual_W": q_gen - total_removed,
        "length_m": L,
    }


def outer_contour_facets(mesh, bnd: np.ndarray, seed: np.ndarray, cut: np.ndarray,
                         exclude: Optional[np.ndarray] = None) -> np.ndarray:
    """The boundary facets connected to ``seed`` along the boundary, cut lines excluded.

    Selected by connection, not by radius, so the answer does not depend on the mesh:
    a notch wall belongs to the outer contour however long its facets are.  The cut
    lines of a wedge are the only boundary joining the outer contour to the bore, so
    without them the walk stays on the outer contour.  A cross-section where it would
    still reach the bore (a cut the mesh did not recognise) keeps the seed: a film on
    the bore would be far worse than a short wall.
    """
    if seed.size == 0:
        return seed
    walk = np.setdiff1d(bnd, cut) if cut.size else bnd
    if exclude is not None and exclude.size:        # internal interfaces (the slip rings) are never part of the exterior
        walk = np.setdiff1d(walk, exclude)
    nodes = mesh.facets[:, walk]
    at_node: dict[int, list[int]] = {}
    for i, (a, b) in enumerate(nodes.T):
        at_node.setdefault(int(a), []).append(i)
        at_node.setdefault(int(b), []).append(i)
    seen = np.isin(walk, seed)
    stack = list(np.flatnonzero(seen))
    while stack:
        for n in nodes[:, stack.pop()]:
            for j in at_node[int(n)]:
                if not seen[j]:
                    seen[j] = True
                    stack.append(j)
    contour = walk[seen]
    r = np.hypot(mesh.p[0], mesh.p[1])
    if cut.size and r[mesh.facets[:, contour]].min() <= r[mesh.facets[:, bnd]].min() * (1.0 + 1e-6):
        return seed
    return contour


def wedge_cut_facets(mesh, bnd: np.ndarray, *, tol_rad: float = 2e-3) -> np.ndarray:
    """The boundary facets lying on the two radial CUT lines of a symmetry wedge.

    2026-09-09.  A sector mesh (a quarter, a half) has four kinds of boundary:
    the housing arc, the bore arc, and the two rays it was cut along.  The rays
    are symmetry planes — adiabatic, nothing crosses them — and the films must
    never be applied to them.  The housing rule selects facets by radius, so the
    outer 10 % of each ray used to be swept into the coolant film; on the G2's
    quarter that pinned the yoke at both cuts and left the two edge slots 3 K
    cooler than the four between them, which the user read as a machine that
    heats unevenly (user: "the unevenness worries me, check the boundary conditions").

    Recognised on the MESH, not from a parameter the solver does not have: the
    nodes' angular span is measured about their mean direction (so a wedge
    straddling −180° is handled), a span short of the full circle says "wedge",
    and a facet whose BOTH ends sit on the span's extreme angle is a cut facet.
    A groove wall in the housing is radial too, but it lies inside the span and
    is left alone.  A full disk (span ≈ 2π) returns nothing, so every full-disk
    answer is bit for bit what it was.
    """
    if bnd.size == 0:
        return np.array([], int)
    p = mesh.p
    r = np.hypot(p[0], p[1])
    th = np.arctan2(p[1], p[0])
    ok = r > 1e-9                       # the axis has no angle
    if not ok.any():
        return np.array([], int)
    c = np.exp(1j * th[ok]).sum()
    mean = float(np.angle(c)) if abs(c) > 1e-9 else 0.0
    d = np.angle(np.exp(1j * (th - mean)))          # wrapped to (-pi, pi]
    lo, hi = float(d[ok].min()), float(d[ok].max())
    if hi - lo > 2.0 * np.pi - 0.05:
        return np.array([], int)                    # a full disk: no cut
    fn = mesh.facets[:, bnd]
    d0, d1 = d[fn[0]], d[fn[1]]
    r0, r1 = r[fn[0]], r[fn[1]]
    on_lo = (np.abs(d0 - lo) < tol_rad) & (np.abs(d1 - lo) < tol_rad)
    on_hi = (np.abs(d0 - hi) < tol_rad) & (np.abs(d1 - hi) < tol_rad)
    # …and radial: the two ends at different radii (an arc facet that happens to
    # end on the cut angle is the housing's own, and it keeps its film)
    radial = np.abs(r0 - r1) > 0.25 * np.hypot(p[0][fn[0]] - p[0][fn[1]],
                                               p[1][fn[0]] - p[1][fn[1]])
    return bnd[(on_lo | on_hi) & radial]


def wedge_periodic_pairs(mesh, cut_sel: np.ndarray, side: Optional[np.ndarray] = None,
                         *, tol_rel: float = 1e-6):
    """``(slave, master)`` node pairs that tie the two cuts of a wedge, or two empty arrays.

    2026-12-21.  The nodes of the END cut, turned back by the wedge angle, must
    land on the nodes of the START cut (within ``tol_rel`` of the outer radius,
    and on the same side of the slip line: the sliding band carries a rotor and
    a stator copy of each node there).  The pairing is all or nothing: one
    unpaired node means the cut meshes do not match (a wedge that is not a
    rotational period, or a mesh that was not built periodic), and the cuts
    then stay adiabatic.  A node on the axis lies on both cuts and is left
    alone.
    """
    none = (np.array([], int), np.array([], int))
    if cut_sel.size == 0:
        return none
    p = mesh.p
    r = np.hypot(p[0], p[1])
    th = np.arctan2(p[1], p[0])
    ok = r > 1e-9
    c = np.exp(1j * th[ok]).sum()
    mean = float(np.angle(c)) if abs(c) > 1e-9 else 0.0
    d = np.angle(np.exp(1j * (th - mean)))
    lo, hi = float(d[ok].min()), float(d[ok].max())
    nodes = np.unique(mesh.facets[:, cut_sel])
    nodes = nodes[r[nodes] > 1e-9]
    tol_a = 2e-3
    lo_n = nodes[np.abs(d[nodes] - lo) < tol_a]
    hi_n = nodes[np.abs(d[nodes] - hi) < tol_a]
    if lo_n.size == 0 or lo_n.size != hi_n.size or np.intersect1d(lo_n, hi_n).size:
        return none
    span = hi - lo
    ca, sa = np.cos(-span), np.sin(-span)
    back = np.vstack([ca * p[0, hi_n] - sa * p[1, hi_n], sa * p[0, hi_n] + ca * p[1, hi_n]])
    # the side is a third coordinate, far apart: a rotor copy never pairs with a stator copy
    sd = (np.zeros(p.shape[1]) if side is None else np.asarray(side, float)) * 10.0 * float(r.max())
    from scipy.spatial import cKDTree as _KDTree
    dist, j = _KDTree(np.vstack([p[:, lo_n], sd[lo_n]]).T).query(np.vstack([back, sd[hi_n]]).T)
    master = lo_n[j]
    if (dist > tol_rel * float(r.max())).any() or np.unique(master).size != master.size:
        return none
    return hi_n.astype(int), master.astype(int)


def _solve_tied(K, f, slave: np.ndarray, master: np.ndarray, spsolve) -> np.ndarray:
    """Solve ``K·T = f`` with ``T[slave] = T[master]`` imposed exactly.

    Master-slave elimination: ``T = P·T_r``, ``Pᵀ K P · T_r = Pᵀ f``.  Adding a
    slave's row onto its master's is what lets the heat flow through the tie,
    and the sum of all rows (the heat balance) is unchanged.  ``K`` may carry
    extra rows beyond the mesh nodes (the lumped nodes); they keep their own
    unknowns.  No pairs: the plain solve, bit for bit.
    """
    if slave.size == 0:
        return np.asarray(spsolve(K, f), float)
    from scipy.sparse import csr_matrix as _csr
    n = K.shape[0]
    target = np.arange(n)
    target[slave] = master
    keep = np.ones(n, bool)
    keep[slave] = False
    col = -np.ones(n, int)
    col[keep] = np.arange(int(keep.sum()))
    P = _csr((np.ones(n), (np.arange(n), col[target])), shape=(n, int(keep.sum())))
    Kr = (P.T @ K @ P).tocsr()
    fr = P.T @ np.asarray(f, float)
    return np.asarray(P @ np.asarray(spsolve(Kr, fr), float), float)


def _domain_boundary_flux(p: np.ndarray, t: np.ndarray, flux: np.ndarray,
                          mask: np.ndarray) -> float:
    """∮ q·n dl over the boundary of the elements in ``mask`` [W per metre of stack].

    Positive = heat LEAVING the region.  Written as an explicit facet walk
    rather than a scikit-fem ``Functional`` because the surface wanted here is
    an INTERIOR one (the copper/insulation interface), and the element-constant
    flux is discontinuous across it: the honest reading is the one taken on the
    region's OWN side, which an interior-facet basis would have to be told
    anyway.

    Why it exists: until the slot air was meshed, the winding was a set of
    islands lumped onto the tooth wall through a liner conductance, and the
    watts on that link were the answer to "does the copper's heat actually get
    out through its insulation".  With the liner and the fill meshed the link is
    gone, and this integral is the same question asked of the real elements —
    and it is falsifiable, because in steady state it must equal the copper loss
    deposited inside the region.
    """
    m = int(t.shape[1])
    if m == 0 or not mask.any():
        return 0.0
    ends = np.hstack([t[[0, 1]], t[[1, 2]], t[[2, 0]]])       # (2, 3m)
    owner = np.tile(np.arange(m), 3)
    key = np.sort(ends, axis=0)
    _, inv = np.unique(key, axis=1, return_inverse=True)
    inv = np.asarray(inv).ravel()
    he_in = mask[owner]
    # An edge is on the region's boundary when exactly ONE of its (one or two)
    # half-edges belongs to the region: the mesh boundary counts, an interior
    # edge between two masked elements does not.
    n_in = np.bincount(inv, weights=he_in.astype(float), minlength=inv.max() + 1)
    sel = he_in & (n_in[inv] == 1.0)
    if not sel.any():
        return 0.0
    a = ends[0][sel]; b = ends[1][sel]; o = owner[sel]
    dx = p[0, b] - p[0, a]; dy = p[1, b] - p[1, a]
    ln = np.hypot(dx, dy)
    ln = np.where(ln > 1e-15, ln, 1e-15)
    nx, ny = dy / ln, -dx / ln                    # one of the two unit normals
    cx = p[0, t[:, o]].mean(axis=0); cy = p[1, t[:, o]].mean(axis=0)
    mx = 0.5 * (p[0, a] + p[0, b]); my = 0.5 * (p[1, a] + p[1, b])
    sgn = np.sign((mx - cx) * nx + (my - cy) * ny)   # make it point OUTWARD
    sgn = np.where(sgn == 0.0, 1.0, sgn)
    return float(np.sum((flux[0, o] * nx + flux[1, o] * ny) * sgn * ln))


def _robin_forms(h: float, t_sink: float):
    """(bilinear, linear) convection forms for ONE surface, closed over its own
    h and sink.

    A closure rather than default arguments on the form body: scikit-fem
    inspects the decorated function's signature, so an extra ``_h=h`` parameter
    is a change to the form's contract and not a private detail.  Building the
    pair per surface is what lets the outer housing and the rotor bore carry
    different coefficients into ONE stiffness matrix.
    """
    from skfem import BilinearForm, LinearForm

    @BilinearForm
    def robin(u, v, w):
        return h * u * v

    @LinearForm
    def robin_rhs(v, w):
        return h * t_sink * v

    return robin, robin_rhs


def _volume_sink_forms(t_sink: float):
    """(bilinear, linear) forms for ONE lumped volume sink, closed over its sink.

    The mass-type pair ``∫ g·u·v dV`` / ``∫ g·T_sink·v dV``: the same shape as
    the Robin pair one dimension up, and for the same reason — the sink is
    LINEAR in T, so it belongs in the stiffness matrix and the equilibrium is
    solved rather than iterated.  ``g`` arrives as a per-element field so one
    form serves any set of tags; the sink temperature is a closure for the same
    reason ``_robin_forms`` uses one (scikit-fem reads the decorated function's
    signature, so an extra parameter would be a change to the form's contract).
    """
    from skfem import BilinearForm, LinearForm

    @BilinearForm
    def mass(u, v, w):
        return w["g"] * u * v

    @LinearForm
    def mass_rhs(v, w):
        return w["g"] * t_sink * v

    return mass, mass_rhs


def _match_element_order(mesh, t_sub: np.ndarray) -> np.ndarray:
    """Index array ``order`` so that a per-element field in OUR ``t_sub`` order,
    indexed ``field[order]``, lines up with the mesh's internal element order
    (what ElementTriP0 expects).  MeshTri usually preserves order; we match by the
    sorted-node-triple key to be safe."""
    def keys(t):
        s = np.sort(np.asarray(t, np.int64), axis=0)
        return s[0] * 1_000_000_000 + s[1] * 1_000_000 + s[2]
    mine = keys(t_sub)
    theirs = keys(mesh.t)
    if np.array_equal(mine, theirs):
        return np.arange(t_sub.shape[1])
    sorter = np.argsort(mine)
    return sorter[np.searchsorted(mine, theirs, sorter=sorter)]
