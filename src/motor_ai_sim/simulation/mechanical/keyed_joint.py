"""A hub keyed into the rotor bore: it can press on the ring, it cannot pull.

The solver used to know two hubs.  ``bonded`` makes the ring and the hub one
piece, so at speed the hub holds the ring back with a tension no press fit and
no row of keys can carry.  ``separation`` lets go, but then nothing carries the
torque and nothing centres the ring: a mechanism, not a joint.

``keyed`` is the joint in between:

* RADIALLY it is a one-sided contact with a signed cold fit: a press fit starts
  with its Lame pressure, loses it as the ring grows, opens, and from then on
  the ring carries itself;
* the KEYS hold the ring centred and against turning.  They are written as what
  they do and not as what they look like: the mean relative motion of the two
  sides (translation, and rotation about the axis) is zero.  The force of those
  rows is spread evenly over the bore, so the ring between two poles is free to
  stretch over the hub.  Tying every point tangentially instead would let the
  hub carry the hoop force of the ring, which is the bonded answer again.

NOT in this model: the local stress at a key, a screw or a pin.

Under ``band_fit`` a temperature acts on the hub the way it acts on a sleeve:
it changes the fit.  An aluminium hub grows more than the steel ring around it
and presses from inside.  That needs the real cold fit: a few hundredths of a
millimetre decide between a hub that hangs loose and one that splits the ring.
Without a given fit the joint is line to line and stays so, and the answer says
that the heat is not counted.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

import numpy as np
import scipy.sparse as sp

#: Largest cold radial fit accepted, mm, either way: a typing error guard.
MAX_FIT_MM = 1.0


@dataclass
class KeyRows:
    """Rows ``mean relative motion = 0`` of every keyed joint."""
    G: Any                  # (n_rows, ndof) sparse
    tang: np.ndarray        # (n_rows, n_pairs): tangential force on side A per unit multiplier
    torque: np.ndarray      # (n_rows,): moment about the axis on side A per unit multiplier, m

    @property
    def n_rows(self) -> int:
        return int(self.G.shape[0])


def keyed_pairs(cs) -> np.ndarray:
    """Mask of the pairs that belong to a keyed joint."""
    k = getattr(cs, "pair_keyed", np.zeros(0, bool))
    return k if np.size(k) == cs.n_pairs else np.zeros(cs.n_pairs, dtype=bool)


def key_rows(cs, ndof: int) -> Optional[KeyRows]:
    """The key rows of a contact system, or None without a keyed joint.

    The full rotor gets three rows per joint.  A cyclic sector gets the rotation
    alone: a common shift of the ring is not periodic, so the ties of the cut
    faces have removed it already."""
    keyed = keyed_pairs(cs)
    if not keyed.any():
        return None
    # arc length that belongs to each pair
    share = np.asarray(cs.W_gap.T @ cs.facet_length).reshape(-1)
    tangent = np.stack([-cs.pair_n[:, 1], cs.pair_n[:, 0]], axis=1)
    rows, cols, vals, tang, torque = [], [], [], [], []
    for k in np.unique(np.asarray(cs.pair_iface)[keyed]):
        idx = np.flatnonzero((np.asarray(cs.pair_iface) == k) & keyed)
        w = share[idx] / share[idx].sum()
        x, y = cs.pair_pos[idx].T
        r_mean = float((w * np.hypot(x, y)).sum())
        moves = [np.stack([-y, x], axis=1) / r_mean]           # turning
        if getattr(cs, "cyclic", None) is None:                # shifting
            moves += [np.tile([1.0, 0.0], (idx.size, 1)),
                      np.tile([0.0, 1.0], (idx.size, 1))]
        for d in moves:
            c = w[:, None] * d
            rows.append(np.full(4 * idx.size, len(tang)))
            cols.append(cs.pair_dofs[idx].reshape(-1))         # ax, ay, bx, by
            vals.append(np.hstack([-c, c]).reshape(-1))
            t = np.zeros(cs.n_pairs)
            t[idx] = np.einsum("ij,ij->i", c, tangent[idx])
            tang.append(t)
            torque.append(float((x * c[:, 1] - y * c[:, 0]).sum()))
    G = sp.coo_matrix((np.concatenate(vals),
                       (np.concatenate(rows), np.concatenate(cols))),
                      shape=(len(tang), ndof)).tocsr()
    return KeyRows(G=G, tang=np.array(tang), torque=np.array(torque))


def apply_hub_fit(cs, mech: Dict[str, Any], dT_part: Dict[str, float],
                  heat_changes_fit: bool) -> Optional[Dict[str, Any]]:
    """Write the fit of a keyed hub into the stress-free gaps of its pairs.

    Returns what was applied (mm, radial, + = interference), None when the hub
    is not keyed.  ``heat_changes_fit``: the parts are solved without their own
    thermal strain, so their free growth at the bore enters here."""
    it = cs.iface("shaft_rotor")
    if it is None or it.spec.type != "keyed" or not it.n_pairs:
        return None
    on = keyed_pairs(cs) & (np.asarray(cs.pair_iface)
                            == next(i for i, o in enumerate(cs.interfaces) if o is it))
    r = float(np.hypot(*cs.pair_pos[on].T).mean())
    given = it.spec.fit_mm is not None
    growth = 0.0
    if heat_changes_fit and given:
        free = {n: mech[n].cte_pair()[0] * float(dT_part.get(n, 0.0))
                for n in ("shaft", "rotor") if n in mech}
        growth = r * (free.get("shaft", 0.0) - free.get("rotor", 0.0))
    cold = float(it.spec.fit_mm or 0.0)
    fit = cold * 1e-3 + growth
    cs.pair_g0 = np.array(cs.pair_g0, dtype=float, copy=True)
    cs.pair_g0[on] -= fit
    return {"radius_mm": r * 1e3, "fit_given": given, "fit_cold_mm": cold,
            "fit_effective_mm": fit * 1e3, "thermal_growth_mm": growth * 1e3}
