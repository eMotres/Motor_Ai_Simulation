"""Small, side effect controlled helpers for candidate-only static demag."""
from __future__ import annotations

import numpy as np

from .demag import DEMAG_TOL, MagnetDemag


def worst_components(dm: MagnetDemag, samples):
    """Return the B components corresponding to each element's worst H.

    Each sample is judged by a disposable native ``MagnetDemag`` instance, so
    screening never mutates the persistent Br map.
    """
    if not samples:
        raise ValueError("static demag needs at least one solved field")
    n = dm.br.size
    best_h = np.full(n, np.inf)
    best_bx = np.zeros(n)
    best_by = np.zeros(n)
    for bx, by in samples:
        probe = MagnetDemag.__new__(MagnetDemag)
        probe.mesh, probe.br, probe.mags = dm.mesh, dm.br.copy(), dm.mags
        probe.H_first = np.full(n, np.nan)
        probe.H_worst = np.full(n, np.inf)
        probe.seen = {}
        probe.update(np.asarray(bx, float), np.asarray(by, float))
        take = probe.H_worst < best_h
        best_h[take] = probe.H_worst[take]
        best_bx[take] = np.asarray(bx, float)[take]
        best_by[take] = np.asarray(by, float)[take]
    covered = np.concatenate([np.asarray(d["idx"], int) for d in dm.mags])
    if covered.size == 0 or not np.all(np.isfinite(best_h[covered])):
        raise ValueError("static demag did not cover every magnet element")
    return best_bx, best_by, best_h


def magnet_image_orbits(element_dofs, rotor_dofs, rotor_images, magnet_indices):
    """Find exact magnet triangle orbits from the audited sixth DOF images.

    The DOF images, unlike centroid proximity, include cut aliases and the
    quadratic edge nodes.  The orbit length follows the actual rotor topology.
    """
    edofs = np.asarray(element_dofs, int)
    rotor_dofs = np.asarray(rotor_dofs, int)
    magnets = set(map(int, magnet_indices))
    lookup = {tuple(sorted(edofs[:, i])): i for i in magnets}
    if len(lookup) != len(magnets):
        raise ValueError("magnet triangle DOF sets are not unique")
    local = {int(dof): i for i, dof in enumerate(rotor_dofs)}
    images = []
    for source, _sign in rotor_images:
        source = np.asarray(source, int)
        if source.shape != rotor_dofs.shape:
            raise ValueError("rotor image has incompatible DOFs")
        if source.min() < 0 or source.max() >= rotor_dofs.size:
            raise ValueError("rotor image contains an invalid DOF index")
        image = {}
        for i in magnets:
            try:
                source_dofs = tuple(sorted(int(rotor_dofs[source[local[int(dof)]]])
                                           for dof in edofs[:, i]))
                image[i] = lookup[source_dofs]
            except (KeyError, IndexError) as exc:
                raise ValueError("magnet triangle lacks an exact sixth image") from exc
        if set(image.values()) != magnets:
            raise ValueError("magnet image is not bijective")
        images.append(image)
    remaining = set(magnets)
    orbits = []
    while remaining:
        i = min(remaining)
        orbit = {i}
        frontier = [i]
        while frontier:
            for j in images[0:1]:
                target = j[frontier.pop()]
                if target not in orbit:
                    orbit.add(target)
                    frontier.append(target)
        if not orbit <= remaining:
            raise ValueError("magnet image orbits overlap")
        for j in orbit:
            if any(image[j] not in orbit for image in images):
                raise ValueError("magnet image orbit is not closed")
        orbits.append(np.array(sorted(orbit), int))
        remaining -= orbit
    elements = np.array(sorted(magnets), int)
    position = {int(element): i for i, element in enumerate(elements)}
    sixth = np.array([position[images[0][int(element)]]
                      for element in elements], int)
    power = np.arange(elements.size)
    for image in images:
        power = sixth[power]
        observed = np.array([position[image[int(element)]]
                             for element in elements], int)
        if not np.array_equal(observed, power):
            raise ValueError("sixth magnet images do not compose consistently")
    # One electrical period contains six sixth turns.  Use that period map
    # with the native rotor-history transfer, after proving it has the same
    # complete orbit as the audited sixth images.
    period = np.arange(elements.size)
    for _ in range(6):
        period = sixth[period]
    for orbit in orbits:
        indices = {position[int(i)] for i in orbit}
        seen = {min(indices)}
        j = next(iter(seen))
        while period[j] not in seen:
            j = int(period[j])
            seen.add(j)
        if seen != indices:
            raise ValueError("period image does not cover the sixth orbit")
    return orbits, elements, period


def settle_static_demag(dm: MagnetDemag, samples, *, image=None, tolerance=DEMAG_TOL, areas=None):
    """Apply one native ratchet; the caller must re-solve after any change.

    With ``areas`` the pass is judged by the rule both transient methods use
    (``time_periodic.demag_settled``): the largest area-weighted mean change of
    one magnet.  A single corner element may still creep; it is reported.
    """
    bx, by, _ = worst_components(dm, samples)
    before = dm.br.copy()
    dm.update(bx, by)
    if image is not None:
        from .time_periodic import cycle_min_br
        elements, permutation = image
        dm.br[:] = cycle_min_br(dm.br, elements, permutation)
    delta = float(np.max(np.abs(dm.br - before)))
    if areas is not None:
        from .time_periodic import DEMAG_SETTLE_TOL, br_change, demag_settled
        change = br_change(dm.mags, before, dm.br, areas)
        settled = bool(demag_settled(change))
        return {"settled": settled, "screen_agrees": settled,
                "max_delta_br": delta, "tolerance_br": float(DEMAG_SETTLE_TOL),
                "per_magnet_mean_max": float(change["per_magnet_mean_max"]),
                "area_mean": float(change["area_mean"]),
                "rule": "per_magnet_mean",
                "positions_checked": len(samples),
                "finite_full_coverage": True}
    return {"settled": bool(delta <= tolerance), "screen_agrees": bool(delta <= tolerance),
            "max_delta_br": delta, "tolerance_br": float(tolerance),
            "positions_checked": len(samples),
            "finite_full_coverage": True}
