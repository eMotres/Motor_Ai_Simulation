"""Linear elasticity on quadratic tetrahedra: stiffness, mass, loads and stress (numpy only).

Units everywhere in this package: mm, N, MPa, tonne, second (so 1 N = 1 t·mm/s², frequencies come out in rad/s and Hz, density is in
t/mm³ = kg/m³ × 1e-12).  Small displacements, isotropic linear material per body.

The element is the 10-node tetrahedron with 4 integration points for the stiffness and 14 for the mass (the element CalculiX calls
C3D10).  Curved edges are taken as they are (isoparametric).  Node order: corners 0-3, then the mid nodes of the edges
(0,1) (1,2) (2,0) (0,3) (1,3) (2,3).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp

EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
#: gmsh writes the last two mid nodes the other way round
FROM_GMSH = (0, 1, 2, 3, 4, 5, 6, 7, 9, 8)
_CHUNK = 20000

_a, _b = 0.5854101966249685, 0.1381966011250105
QP4 = np.array([[_b, _b, _b], [_a, _b, _b], [_b, _a, _b], [_b, _b, _a]])
QW4 = np.full(4, 1.0 / 24.0)


def _qp14():
    """Degree 5, 14 points, positive weights (Walkington)."""
    a1, a2, a3 = 0.31088591926330060980, 0.092735250310891226402, 0.045503704125649649492
    w1, w2, w3 = 0.018781320953002641800, 0.012248840519393658257, 0.0070910034628469110730
    pts, wts = [], []
    for a, w in ((a1, w1), (a2, w2)):
        b = 1 - 3 * a
        for p in ((a, a, a), (b, a, a), (a, b, a), (a, a, b)):
            pts.append(p); wts.append(w)
    c = 0.5 - a3
    for p in ((c, a3, a3), (a3, c, a3), (a3, a3, c), (c, c, a3), (c, a3, c), (a3, c, c)):
        pts.append(p); wts.append(w3)
    return np.array(pts), np.array(wts)


QP14, QW14 = _qp14()

#: 7-point rule on the triangle, degree 5 (area 1/2)
_t = np.sqrt(15.0)
QT7 = np.array([[1 / 3, 1 / 3]] + [[p, p] for p in ((6 - _t) / 21,)] + [[(9 + 2 * _t) / 21, (6 - _t) / 21], [(6 - _t) / 21, (9 + 2 * _t) / 21]]
               + [[(6 + _t) / 21, (6 + _t) / 21], [(9 - 2 * _t) / 21, (6 + _t) / 21], [(6 + _t) / 21, (9 - 2 * _t) / 21]])
QTW7 = np.array([9 / 80] + [(155 - _t) / 2400] * 3 + [(155 + _t) / 2400] * 3)


def shape(p):
    """Shape functions at points ``p`` (q,3): (q,10)."""
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    l0 = 1 - x - y - z
    return np.stack([l0 * (2 * l0 - 1), x * (2 * x - 1), y * (2 * y - 1), z * (2 * z - 1),
                     4 * l0 * x, 4 * x * y, 4 * y * l0, 4 * l0 * z, 4 * x * z, 4 * y * z], axis=1)


def dshape(p):
    """Derivatives with respect to the reference coordinates: (q,10,3)."""
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    l0, o = 1 - x - y - z, np.zeros(len(p))
    a = 1 - 4 * l0
    d = np.empty((len(p), 10, 3))
    rows = [(a, a, a), (4 * x - 1, o, o), (o, 4 * y - 1, o), (o, o, 4 * z - 1),
            (4 * (l0 - x), -4 * x, -4 * x), (4 * y, 4 * x, o), (-4 * y, 4 * (l0 - y), -4 * y),
            (-4 * z, -4 * z, 4 * (l0 - z)), (4 * z, o, 4 * x), (o, 4 * z, 4 * y)]
    for i, r in enumerate(rows):
        for k in range(3):
            d[:, i, k] = r[k]
    return d


def tri_shape(p):
    x, y = p[:, 0], p[:, 1]
    l0 = 1 - x - y
    return np.stack([l0 * (2 * l0 - 1), x * (2 * x - 1), y * (2 * y - 1), 4 * l0 * x, 4 * x * y, 4 * y * l0], axis=1)


def tri_dshape(p):
    x, y = p[:, 0], p[:, 1]
    l0, o = 1 - x - y, np.zeros(len(p))
    a = 1 - 4 * l0
    d = np.empty((len(p), 6, 2))
    for i, r in enumerate([(a, a), (4 * x - 1, o), (o, 4 * y - 1), (4 * (l0 - x), -4 * x), (4 * y, 4 * x), (-4 * y, 4 * (l0 - y))]):
        d[:, i, 0], d[:, i, 1] = r
    return d


@dataclass
class Material:
    """One card: E in MPa, density in kg/m³, yield in MPa (None = the card has none), alpha in 1/K."""
    name: str
    E: float
    nu: float
    rho: float
    yield_mpa: float | None = None
    alpha: float | None = None

    @property
    def lame(self):
        return self.E * self.nu / ((1 + self.nu) * (1 - 2 * self.nu)), self.E / (2 * (1 + self.nu))


@dataclass
class TetMesh:
    nodes: np.ndarray                      # (n,3) mm
    tets: np.ndarray                       # (m,10), the order of this module
    body: np.ndarray                       # (m,) index into the bodies
    tris: np.ndarray = field(default_factory=lambda: np.zeros((0, 6), int))     # boundary triangles (corners, mids 01 12 20)
    tri_face: np.ndarray = field(default_factory=lambda: np.zeros(0, int))      # which face each triangle lies on

    @property
    def n(self):
        return len(self.nodes)


class MeshError(ValueError):
    """The mesh cannot be computed with (the text may be shown to the user)."""


def jacobians(nodes, tets, dN):
    """(m,q,3,3) dx/dxi."""
    return np.einsum("mai,qaj->mqij", nodes[tets], dN, optimize=True)


def det_inv(J):
    c = np.empty_like(J)
    c[..., 0, 0] = J[..., 1, 1] * J[..., 2, 2] - J[..., 1, 2] * J[..., 2, 1]
    c[..., 0, 1] = J[..., 0, 2] * J[..., 2, 1] - J[..., 0, 1] * J[..., 2, 2]
    c[..., 0, 2] = J[..., 0, 1] * J[..., 1, 2] - J[..., 0, 2] * J[..., 1, 1]
    c[..., 1, 0] = J[..., 1, 2] * J[..., 2, 0] - J[..., 1, 0] * J[..., 2, 2]
    c[..., 1, 1] = J[..., 0, 0] * J[..., 2, 2] - J[..., 0, 2] * J[..., 2, 0]
    c[..., 1, 2] = J[..., 0, 2] * J[..., 1, 0] - J[..., 0, 0] * J[..., 1, 2]
    c[..., 2, 0] = J[..., 1, 0] * J[..., 2, 1] - J[..., 1, 1] * J[..., 2, 0]
    c[..., 2, 1] = J[..., 0, 1] * J[..., 2, 0] - J[..., 0, 0] * J[..., 2, 1]
    c[..., 2, 2] = J[..., 0, 0] * J[..., 1, 1] - J[..., 0, 1] * J[..., 1, 0]
    det = J[..., 0, 0] * c[..., 0, 0] + J[..., 0, 1] * c[..., 1, 0] + J[..., 0, 2] * c[..., 2, 0]
    return det, c / det[..., None, None]


def check_mesh(mesh: TetMesh) -> dict:
    """Volumes per body and the worst element; raises when an element is turned inside out."""
    dN = dshape(QP4)
    vol = np.zeros(len(mesh.tets)); worst = np.inf
    for s in range(0, len(mesh.tets), _CHUNK):
        J = jacobians(mesh.nodes, mesh.tets[s:s + _CHUNK], dN)
        det, _ = det_inv(J)
        worst = min(worst, float((det.min(axis=1) / np.maximum(det.mean(axis=1), 1e-300)).min()))
        vol[s:s + _CHUNK] = det @ QW4
    if (vol <= 0).any() or worst <= 0:
        raise MeshError("The mesh has elements that are turned inside out")
    return {"volume": np.bincount(mesh.body, weights=vol), "worst_ratio": worst, "element_volume": vol}


class Pattern:
    """The node-pair pattern of the mesh: element (a,b) block -> place in the block matrix; built once for K and M."""

    def __init__(self, mesh: TetMesh):
        n, t = mesh.n, mesh.tets.astype(np.int64)
        key = (np.repeat(t, 10, axis=1) * n + np.tile(t, (1, 10))).ravel()
        uniq, inv = np.unique(key, return_inverse=True)
        self.n, self.map = n, inv.reshape(len(t), 100).astype(np.int32)
        self.cols = (uniq % n).astype(np.int32)
        self.ptr = np.zeros(n + 1, np.int64)
        np.add.at(self.ptr, uniq // n + 1, 1)
        self.ptr = np.cumsum(self.ptr).astype(np.int32)
        self.nnz = len(uniq)


def assemble(mesh: TetMesh, mats: list[Material], *, mass=True, pattern: Pattern | None = None):
    """``(K, M)`` as block matrices (3 x 3 blocks); M is None without ``mass``."""
    pat = pattern or Pattern(mesh)
    lam = np.array([m.lame[0] for m in mats])[mesh.body]
    mu = np.array([m.lame[1] for m in mats])[mesh.body]
    rho = np.array([m.rho * 1e-12 for m in mats])[mesh.body]
    kd = np.zeros((pat.nnz, 3, 3))
    md = np.zeros(pat.nnz) if mass else None
    dN, N14, dN14 = dshape(QP4), shape(QP14), dshape(QP14)
    NN = np.einsum("q,qa,qb->qab", QW14, N14, N14).reshape(14, 100)
    for s in range(0, len(mesh.tets), _CHUNK):
        e = slice(s, s + _CHUNK)
        idx = pat.map[e].ravel()
        det, inv = det_inv(jacobians(mesh.nodes, mesh.tets[e], dN))
        G = np.einsum("qaj,mqji->mqai", dN, inv, optimize=True)                     # dN/dx
        w = det * QW4
        H = np.einsum("mq,mqai,mqbj->mabij", w, G, G, optimize=True)                # ∫ dNa/dxi dNb/dxj
        tr = np.einsum("mabii->mab", H)
        l_, u_ = lam[e][:, None, None], mu[e][:, None, None]
        for i in range(3):
            for j in range(3):
                b = l_ * H[..., i, j] + u_ * H[..., j, i]
                if i == j:
                    b = b + u_ * tr
                kd[:, i, j] += np.bincount(idx, weights=b.ravel(), minlength=pat.nnz)
        if mass:
            det14, _ = det_inv(jacobians(mesh.nodes, mesh.tets[e], dN14))
            md += np.bincount(idx, weights=((det14 * rho[e][:, None]) @ NN).ravel(), minlength=pat.nnz)
    shape_ = (3 * mesh.n, 3 * mesh.n)
    K = sp.bsr_matrix((kd, pat.cols, pat.ptr), shape=shape_)
    if not mass:
        return K, None
    M = sp.bsr_matrix((md[:, None, None] * np.eye(3), pat.cols, pat.ptr), shape=shape_)
    return K, M


def consistent_mass_vector(mesh: TetMesh, mats: list[Material]):
    """∫ rho N dV per node (t): the weight per node is this times the acceleration."""
    out = np.zeros(mesh.n)
    N14, dN14 = shape(QP14), dshape(QP14)
    rho = np.array([m.rho * 1e-12 for m in mats])[mesh.body]
    for s in range(0, len(mesh.tets), _CHUNK):
        e = slice(s, s + _CHUNK)
        det, _ = det_inv(jacobians(mesh.nodes, mesh.tets[e], dN14))
        np.add.at(out, mesh.tets[e], (det * QW14 * rho[e][:, None]) @ N14)
    return out


def thermal_load(mesh: TetMesh, mats: list[Material], dT: np.ndarray):
    """The nodal forces of a free expansion that is held back; ``dT`` per body in K."""
    f = np.zeros((mesh.n, 3))
    dN = dshape(QP4)
    beta = np.array([(3 * m.lame[0] + 2 * m.lame[1]) * (m.alpha or 0.0) for m in mats]) * np.asarray(dT, float)
    for s in range(0, len(mesh.tets), _CHUNK):
        e = slice(s, s + _CHUNK)
        det, inv = det_inv(jacobians(mesh.nodes, mesh.tets[e], dN))
        G = np.einsum("qaj,mqji->mqai", dN, inv, optimize=True)
        np.add.at(f, mesh.tets[e], np.einsum("mq,mqai->mai", det * QW4 * beta[mesh.body[e]][:, None], G, optimize=True))
    return f.ravel()


@dataclass
class Surface:
    """Integration data of a set of boundary triangles."""
    tris: np.ndarray
    N: np.ndarray            # (7,6)
    w: np.ndarray            # (k,7) area weights
    normal: np.ndarray       # (k,7,3) unit normals, out of the part
    x: np.ndarray            # (k,7,3)

    @property
    def area(self):
        return float(self.w.sum())

    def nodal(self, n, values):
        """∫ N·values dA; ``values`` (k,7) or (k,7,3)."""
        out = np.zeros((n,) + values.shape[2:])
        np.add.at(out, self.tris, np.einsum("kq,qa,kq...->ka...", self.w, self.N, values, optimize=True))
        return out


def surface(mesh: TetMesh, sel: np.ndarray) -> Surface:
    t = mesh.tris[sel]
    N, d = tri_shape(QT7), tri_dshape(QT7)
    X = mesh.nodes[t]
    g = np.einsum("kai,qaj->kqij", X, d, optimize=True)
    nv = np.cross(g[..., 0], g[..., 1])
    a = np.linalg.norm(nv, axis=-1)
    return Surface(t, N, a * QTW7, nv / a[..., None], np.einsum("qa,kai->kqi", N, X))


_EXTRA = np.linalg.inv(np.column_stack([1 - QP4.sum(axis=1), QP4]))      # 4 integration points -> 4 corners (linear)


def stress(mesh: TetMesh, mats: list[Material], u: np.ndarray, dT=None):
    """Stress at the 4 corners of every element, extrapolated from the integration points: (m,4,6) xx yy zz xy yz zx."""
    U = u.reshape(-1, 3)
    dN = dshape(QP4)
    out = np.empty((len(mesh.tets), 4, 6))
    lam = np.array([m.lame[0] for m in mats])[mesh.body]
    mu = np.array([m.lame[1] for m in mats])[mesh.body]
    th = np.zeros(len(mats)) if dT is None else np.array([(3 * m.lame[0] + 2 * m.lame[1]) * (m.alpha or 0.0) for m in mats]) * np.asarray(dT, float)
    for s in range(0, len(mesh.tets), _CHUNK):
        e = slice(s, s + _CHUNK)
        _, inv = det_inv(jacobians(mesh.nodes, mesh.tets[e], dN))
        G = np.einsum("qaj,mqji->mqai", dN, inv, optimize=True)
        g = np.einsum("mqai,maj->mqij", G, U[mesh.tets[e]], optimize=True)          # du_j/dx_i
        tr = np.einsum("mqii->mq", g)
        l_, m_ = lam[e][:, None], mu[e][:, None]
        t_ = th[mesh.body[e]][:, None]
        sg = np.empty(g.shape[:2] + (6,))
        for k in range(3):
            sg[..., k] = l_ * tr + 2 * m_ * g[..., k, k] - t_
        for k, (i, j) in enumerate(((0, 1), (1, 2), (2, 0))):
            sg[..., 3 + k] = m_ * (g[..., i, j] + g[..., j, i])
        out[e] = np.einsum("cq,mqk->mck", _EXTRA, sg, optimize=True)
    return out


def von_mises(s):
    a, b, c, d, e, f = np.moveaxis(s, -1, 0)
    return np.sqrt(np.maximum(0.5 * ((a - b) ** 2 + (b - c) ** 2 + (c - a) ** 2) + 3 * (d * d + e * e + f * f), 0))


def nodal_average(mesh: TetMesh, corner: np.ndarray, vol: np.ndarray):
    """Volume-weighted mean of the corner stresses per (body, node): never averaged across two materials.  Returns ``(values (k,6), node
    (k,), body (k,), inverse (m,4))``."""
    t = mesh.tets[:, :4].astype(np.int64)
    key = mesh.body[:, None].astype(np.int64) * mesh.n + t
    uniq, inv = np.unique(key.ravel(), return_inverse=True)
    w = np.repeat(vol, 4)
    den = np.bincount(inv, weights=w)
    val = np.stack([np.bincount(inv, weights=w * corner[..., k].ravel()) / den for k in range(6)], axis=1)
    return val, (uniq % mesh.n).astype(int), (uniq // mesh.n).astype(int), inv.reshape(-1, 4)
