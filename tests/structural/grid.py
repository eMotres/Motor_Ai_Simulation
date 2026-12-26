"""Boxes and rings of quadratic tetrahedra without a mesher, for the textbook cases."""
import numpy as np

from motor_ai_sim.structural import fem

_SIX = np.array([[0, 1, 3, 7], [0, 1, 7, 5], [0, 5, 7, 4], [0, 3, 2, 7], [0, 2, 6, 7], [0, 6, 4, 7]])
_F = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])


def quadratic(X, T, body=None, curve=None):
    """Mid nodes on straight edges, or put where ``curve(points)`` wants them; turns every element the right way round."""
    T = T.copy()
    v = np.einsum("mi,mi->m", np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), X[T[:, 3]] - X[T[:, 0]])
    T[v < 0] = T[v < 0][:, [0, 2, 1, 3]]
    e = np.sort(np.stack([T[:, list(p)] for p in fem.EDGES], axis=1).reshape(-1, 2), axis=1)
    u, inv = np.unique(e, axis=0, return_inverse=True)
    mid = X[u].mean(axis=1)
    if curve:
        mid = curve(mid, X[u[:, 0]], X[u[:, 1]])
    tets = np.hstack([T, inv.reshape(-1, 6) + len(X)])
    f = tets[:, [[0, 2, 1, 6, 5, 4], [0, 1, 3, 4, 8, 7], [1, 2, 3, 5, 9, 8], [0, 3, 2, 7, 9, 6]]].reshape(-1, 6)
    _, first, n = np.unique(np.sort(f[:, :3], axis=1), axis=0, return_index=True, return_counts=True)
    tris = f[first[n == 1]]
    return fem.TetMesh(np.vstack([X, mid]), tets, np.zeros(len(T), int) if body is None else body, tris, np.full(len(tris), -1))


def block(nx, ny, nz):
    """The cells of a grid of (nx+1)(ny+1)(nz+1) points, six tetrahedra each, and the cell of every tetrahedron."""
    i, j, k = [a.ravel() for a in np.meshgrid(range(nx), range(ny), range(nz), indexing="ij")]
    p = lambda a, b, c: (i + a) * (ny + 1) * (nz + 1) + (j + b) * (nz + 1) + k + c
    cell = np.stack([p(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)], axis=1)
    return cell[:, _SIX].reshape(-1, 4), np.repeat(i, 6)


def points(xs, ys, zs):
    return np.stack([a.ravel() for a in np.meshgrid(xs, ys, zs, indexing="ij")], axis=1)


def box(lx, ly, lz, nx, ny, nz, bodies=None):
    """Faces: 0 x=0, 1 x=lx, 2 y=0, 3 y=ly, 4 z=0, 5 z=lz."""
    T, ix = block(nx, ny, nz)
    m = quadratic(points(np.linspace(0, lx, nx + 1), np.linspace(0, ly, ny + 1), np.linspace(0, lz, nz + 1)), T, None if bodies is None else bodies(ix))
    c = m.nodes[m.tris[:, :3]]
    for f, (a, v) in enumerate(((0, 0), (0, lx), (1, 0), (1, ly), (2, 0), (2, lz))):
        m.tri_face[(np.abs(c[:, :, a] - v) < 1e-9).all(axis=1)] = f
    return m


def geometry(mesh, bodies=("Body",)):
    lo, hi = mesh.nodes.min(axis=0), mesh.nodes.max(axis=0)
    return {"bodies": [{"name": b} for b in bodies], "faces": [], "diagonal": float(np.linalg.norm(hi - lo))}


STEEL = {"name": "Steel", "E": 210000.0, "nu": 0.3, "rho": 7850.0, "yield_mpa": 355.0, "alpha": 12e-6}


def setup(**kw):
    out = {"bodies": [{"material": dict(STEEL)}], "supports": [], "joints": [], "loads": [], "masses": [], "cases": [], "modes": 0, "power_w": None}
    out.update(kw)
    for l in out["loads"]:
        l.setdefault("case", "")
    return out
