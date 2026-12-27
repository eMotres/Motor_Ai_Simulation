"""Quadratic tetrahedra on the bodies of ``geometry.py``, with gmsh.

Runs in its own child process only and never beside Intel MKL (gmsh is GPL; the rule and the import block are the ones of
``simulation/gmsh_worker_main.py``).  Touching bodies share their nodes (bonded); the ring under a bolt head is cut into the face before
meshing, so it is a true circle and not a jagged set of triangles.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np


class MeshingError(ValueError):
    """The part cannot be meshed with this size; the text is ours and may be shown.  ``sizes``: another size may help, these first
    (``child.call`` tries them before one is proposed to the person)."""

    def __init__(self, text: str, sizes=()):
        super().__init__(text)
        self.sizes = tuple(sizes)


#: (the smallest size at holes and fillets as a part of the mesh size, elements around a full circle); thin places are refined below it by ``_untangle``
RATIOS = ((8.0, 14), (5.0, 12), (3.2, 10), (2.0, 8))
#: the share of the point limit the first estimate may take; the refinement at thin places and the inside need the rest
BUDGET = 0.85
#: gmsh: the sizes on the edges spread over the faces but not into the inside, which grows coarser by itself (a fifth fewer points)
EXTEND = -2
MAX_ROUNDS = 7
MAX_SPOTS = 1500
#: mm between the end of a hole and the flat face its bolt ring is cut into; ``geometry._hole_ends`` finds the face with the same distance
SEAT_GAP = 0.01
_HOLD_THE_WALL = "Repair the STEP there, or set 'Held at' of these bolts to 'Wall of the hole'"


def neighbours(size: float) -> tuple:
    """The sizes to try when one fails for a reason that depends on the size: the next coarser one, the next finer one, and one more."""
    return tuple(float("%.3g" % (size * k)) for k in (1.2, 1 / 1.2, 1.45))


def build_impl(out_dir: str, geometry: dict, *, size: float, name: str, seats=(), local=None, bond_gap: float = 0.0,
          max_nodes: int = 300_000, ratio: float | None = None) -> dict:
    """Runs in the child process only (``structural/child.py``), as every gmsh call.  Mesh ``bodies.brep`` of ``out_dir`` and write ``<name>.npz``: nodes, tets (gmsh order turned into ours), body, tris, tri_face
    (the face of the STEP), tri_seat (the number of the bolt seat, -1 elsewhere).

    Small holes and fillets are meshed down to ``size / ratio``.  Without ``ratio`` the finest one of RATIOS is taken that stays inside
    ``max_nodes``; the second mesh of a run gets the ratio of the first, so that both differ by their size only.

    Always on one thread: gmsh's parallel tetrahedra (HXT) end in a memory error on assemblies, at every third size, and are slower.

    ``seats`` = ``[{"face": id of the plane, "centre": [x,y,z], "axis": [..], "radius": r}, ...]``; ``local`` = ``{face id: size}``."""
    import gmsh
    from motor_ai_sim.structural.fem import FROM_GMSH
    out = Path(out_dir)
    faces, bodies = geometry["faces"], geometry["bodies"]
    (out / "mesh.at").unlink(missing_ok=True)
    gmsh.initialize(interruptible=False)
    try:
        opt = gmsh.option.setNumber
        opt("General.Terminal", 0); opt("General.NumThreads", 1)
        gmsh.model.add("as_read")
        occ = gmsh.model.occ
        vols = [e for e in occ.importShapes(str(out / "bodies.brep")) if e[0] == 3]
        occ.synchronize()
        if len(vols) != len(bodies):
            raise MeshingError("The bodies could not be read back (%d of %d)" % (len(vols), len(bodies)))
        read_face = _map_read_faces(gmsh, vols, geometry)                # gmsh face of "as_read" -> face id
        seats = _on_their_planes(gmsh, seats, read_face)
        work = "as_read"
        disks = []
        if len(vols) > 1 or seats:
            gmsh.model.add("work"); work = "work"
            if bond_gap > 0:
                opt("Geometry.ToleranceBoolean", float(bond_gap))
            wvols = [e for e in occ.importShapes(str(out / "bodies.brep")) if e[0] == 3]
            for s in seats:
                disks.append((2, occ.addDisk(*s["centre"], s["radius"], s["radius"], zAxis=list(s["axis"]))))
            _, m = occ.fragment(wvols, disks)
            occ.synchronize()
            opt("Geometry.ToleranceBoolean", 0.0)
            body_of, overlap = {}, 0.0
            for b, kids in enumerate(m[:len(wvols)]):
                for d, t in kids:
                    if d != 3:
                        continue
                    if t in body_of:
                        overlap += occ.getMass(3, t)
                    else:
                        body_of[t] = b
            keep = set(body_of)
            stray = [e for e in gmsh.model.getEntities(2) if not len(gmsh.model.getAdjacencies(2, e[1])[0])]
            if stray:                                                    # the part of a seat disk that hangs over a hole or an edge
                occ.remove(stray, recursive=True); occ.synchronize()
            volumes = sorted(keep)
        else:
            body_of = {v[1]: b for b, v in enumerate(vols)}
            overlap, volumes = 0.0, [v[1] for v in vols]
        opt("Mesh.MeshSizeMax", size)
        opt("Mesh.MeshSizeExtendFromBoundary", EXTEND)
        opt("Mesh.Algorithm", 6); opt("Mesh.Algorithm3D", 10 if len(volumes) == 1 else 1)
        opt("Mesh.ElementOrder", 1); opt("Mesh.Optimize", 1)
        if local:
            _local_sizes(gmsh, local, read_face if work == "as_read" else None, faces, size)
        try:
            for q, around in RATIOS:
                if ratio and q != ratio:
                    continue
                opt("Mesh.MeshSizeMin", size / q); opt("Mesh.MeshSizeFromCurvature", around)
                gmsh.model.mesh.clear()
                gmsh.model.mesh.generate(2)
                est = _estimate(gmsh)
                if est <= BUDGET * max_nodes:
                    break
            if est > 1.3 * max_nodes:
                raise _too_many(est, max_nodes, size)
            refined = _untangle(gmsh, volumes, size, q)
            face_of, seat_of = _map_mesh_faces(gmsh, work, volumes, body_of, read_face, geometry, seats, size)
            gmsh.model.setCurrent(work)
            _fill(gmsh, volumes, lambda v: _say(out, bodies[body_of[v]]["name"]))
        except MeshingError:
            raise
        except Exception as ex:                                          # noqa: BLE001 - gmsh's own text names tags nobody knows
            raise MeshingError("%s could not be meshed with a size of %g mm" % (_where(out), size), neighbours(size)) from ex
        gmsh.model.mesh.setOrder(2)
        straightened = _straighten(gmsh, volumes, size, lambda v: bodies[body_of[v]]["name"])
        nt, xyz, _ = gmsh.model.mesh.getNodes()
        xyz = xyz.reshape(-1, 3)
        place = np.full(int(nt.max()) + 1, -1)
        T, B = [], []
        for v in volumes:
            tets = gmsh.model.mesh.getElementsByType(11, v)[1].reshape(-1, 10)
            if not len(tets):
                raise MeshingError("The body %s got no elements with a size of %g mm" % (bodies[body_of[v]]["name"], size), neighbours(size))
            T.append(tets[:, FROM_GMSH]); B.append(np.full(len(tets), body_of[v]))
        T, B = np.concatenate(T).astype(np.int64), np.concatenate(B)
        used = np.unique(T)
        if len(used) > max_nodes:
            raise _too_many(len(used), max_nodes, size)
        order = np.argsort(nt)
        X = xyz[order[np.searchsorted(nt[order], used)]]
        place[used] = np.arange(len(used))
        S, SF, SS = [], [], []
        for (_d, f) in gmsh.model.getEntities(2):
            if f not in face_of:
                continue
            t = gmsh.model.mesh.getElementsByType(9, f)[1].reshape(-1, 6)
            S.append(t); SF.append(np.full(len(t), face_of[f])); SS.append(np.full(len(t), seat_of.get(f, -1)))
        S = place[np.concatenate(S).astype(np.int64)]
        SF, SS = np.concatenate(SF), np.concatenate(SS)
        ok = (S >= 0).all(axis=1)
        T = place[T]
        S, SF, SS = S[ok], SF[ok], SS[ok]
        S = _outward(X, T, S)
        np.savez_compressed(out / (name + ".npz"), nodes=X, tets=T.astype(np.int32), body=B.astype(np.int32), tris=S.astype(np.int32),
                            tri_face=SF.astype(np.int32), tri_seat=SS.astype(np.int32))
        return {"nodes": int(len(X)), "elements": int(len(T)), "size": size, "straightened": straightened, "refined": refined, "ratio": q, "overlap_mm3": round(overlap, 3),
                "faces_without_elements": sorted({f["id"] for f in faces} - set(SF.tolist()))}
    finally:
        gmsh.finalize()


def _crossed(gmsh, volumes) -> np.ndarray:
    """``crossings`` of every body with itself.  Two bodies may cross: parts that sit in each other with a small clearance do so between
    the straight chords of their meshes, and it does no harm because every body is filled by itself."""
    nt, xyz, _ = gmsh.model.mesh.getNodes()
    at, xyz = np.zeros(int(nt.max()) + 1, int), xyz.reshape(-1, 3)
    at[nt] = np.arange(len(nt))
    out = []
    for v in volumes:
        T = np.concatenate([gmsh.model.mesh.getElementsByType(2, t)[1] for _d, t in gmsh.model.getBoundary([(3, v)], oriented=False)])
        out.append(crossings(xyz, at[T.astype(np.int64)].reshape(-1, 3)))
    return np.concatenate(out)


def crossings(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """Where an edge of the triangles goes through a triangle it has no corner in common with: [(x, y, z, edge length), ...]."""
    from scipy.spatial import cKDTree
    E = np.unique(np.sort(T[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1), axis=0)
    A, B = X[E[:, 0]], X[E[:, 1]]
    half, mid = 0.5 * np.linalg.norm(B - A, axis=1), 0.5 * (A + B)
    P = X[T]
    c = P.mean(axis=1)
    R = np.linalg.norm(P - c[:, None], axis=2).max(axis=1)
    out = []
    # triangles in classes of about the same size: a long edge then does not collect every small triangle around it with a large radius
    cls = np.floor(np.log2(np.maximum(R, 1e-9))).astype(int)
    for k in np.unique(cls):
        tri = np.where(cls == k)[0]
        tree, Rmax = cKDTree(c[tri]), R[tri].max()
        for lo in range(0, len(E), 20000):
            e = np.arange(lo, min(lo + 20000, len(E)))
            near = tree.query_ball_point(mid[e], half[e] + Rmax)
            n = np.fromiter((len(q) for q in near), int, len(near))
            if not n.sum():
                continue
            i, j = np.repeat(e, n), tri[np.concatenate([q for q in near if q]).astype(int)]
            ok = (np.minimum(A[i], B[i]) <= P[j].max(axis=1)).all(axis=1) & (np.maximum(A[i], B[i]) >= P[j].min(axis=1)).all(axis=1)
            i, j = i[ok], j[ok]
            ok = ~(T[j][:, :, None] == E[i][:, None, :]).any(axis=(1, 2))
            i, j = i[ok], j[ok]
            if not len(i):
                continue
            d, e1, e2, s = B[i] - A[i], P[j, 1] - P[j, 0], P[j, 2] - P[j, 0], A[i] - P[j, 0]
            h = np.cross(d, e2)
            a = np.einsum("ij,ij->i", e1, h)
            scale = np.linalg.norm(d, axis=1) * np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1)
            flat = np.abs(a) < 1e-9 * scale                              # edge in the plane of the triangle: seen by the other edges
            f = 1.0 / np.where(flat, 1.0, a)
            u = f * np.einsum("ij,ij->i", s, h)
            q = np.cross(s, e1)
            v = f * np.einsum("ij,ij->i", d, q)
            t = f * np.einsum("ij,ij->i", e2, q)
            m = 1e-9
            hit = ~flat & (u >= -m) & (v >= -m) & (u + v <= 1 + m) & (t >= -m) & (t <= 1 + m)
            if hit.any():
                x = A[i[hit]] + t[hit, None] * d[hit]
                out.append(np.column_stack([x, np.maximum(2 * half[i[hit]], R[j[hit]])]))
    return np.concatenate(out) if out else np.zeros((0, 4))


def _untangle(gmsh, volumes, size: float, ratio: float) -> int:
    """At a very thin wall beside a curved face the straight chords of the mesh go through the other side and no volume can be filled.
    Such places are found and meshed finer, and only they.  Returns the number of places."""
    spots = np.zeros((0, 4))
    for _ in range(MAX_ROUNDS):
        hit = _crossed(gmsh, volumes)
        if not len(hit):
            return len(spots)
        # one ball for every group of crossings: centre, and the size that is wanted there
        for x in hit[np.argsort(hit[:, 3])]:
            want = x[3] / 2.5
            if len(spots):
                d = np.linalg.norm(spots[:, :3] - x[:3], axis=1)
                k = int(np.argmin(d))
                if d[k] < 1.5 * x[3]:
                    spots[k, 3] = min(spots[k, 3], want)
                    continue
            spots = np.vstack([spots, [*x[:3], want]])
        if len(spots) > MAX_SPOTS or spots[:, 3].min() < size / 400:
            break
        field = gmsh.model.mesh.field
        for f in field.list():
            field.remove(f)
        balls = []
        for x, y, z, h in spots:
            f = field.add("Ball")
            for name, v in (("XCenter", x), ("YCenter", y), ("ZCenter", z), ("VIn", h), ("VOut", size), ("Radius", 2 * h), ("Thickness", 2 * size)):
                field.setNumber(f, name, v)
            balls.append(f)
        f = field.add("Min")
        field.setNumbers(f, "FieldsList", balls)
        field.setAsBackgroundMesh(f)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(size / ratio, float(spots[:, 3].min())))
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)
    raise MeshingError("The part has a wall or an edge near %s mm that is too thin to be meshed. Repair the STEP there" %
                       ", ".join("%.1f" % v for v in hit[0, :3]))


def _say(out: Path, body: str) -> None:
    """The body that is being filled, for the message of a process that dies on it."""
    (out / "mesh.at").write_text(body, encoding="utf-8")


def _where(out: Path) -> str:
    try:
        return "The body " + (out / "mesh.at").read_text(encoding="utf-8")
    except OSError:
        return "The part"


def _fill(gmsh, volumes, begin=lambda v: None) -> None:
    """Tetrahedra body by body, on the common surface mesh."""
    if len(volumes) == 1:
        begin(volumes[0])
        gmsh.model.mesh.generate(3)
        return
    every = gmsh.model.getEntities()
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    try:
        for v in volumes:
            begin(v)
            gmsh.model.setVisibility(every, 0)
            gmsh.model.setVisibility([(3, v)], 1, recursive=True)
            gmsh.model.mesh.generate(3)
    finally:
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 0)
        gmsh.model.setVisibility(every, 1)


def _estimate(gmsh) -> int:
    """Points of the quadratic mesh of the volume, from the corners on the surface (measured on thin-walled castings: 7.2 to 8 for one)."""
    return int(7.5 * len(gmsh.model.mesh.getNodes()[0]))


def _too_many(points: int, limit: int, size: float) -> MeshingError:
    step = size * math.sqrt(points / limit) * 1.1
    step = round(step, 1 if step < 10 else 0)
    return MeshingError("A size of %g mm gives about %d thousand points; the limit is %d thousand" % (size, points // 1000, limit // 1000),
                        (step, float("%.3g" % (1.3 * step))))


def _map_read_faces(gmsh, vols, geometry):
    """gmsh's faces of the file as read -> the ids of ``geometry``: same body, area and centre."""
    occ = gmsh.model.occ
    out = {}
    for b, v in enumerate(vols):
        first, last = geometry["bodies"][b]["faces"]
        rows = geometry["faces"][first:last]
        C = np.array([[*f["centre"]] for f in rows]); A = np.array([f["area"] for f in rows])
        for d, t in gmsh.model.getBoundary([v], oriented=False, combined=False):
            c, a = np.array(occ.getCenterOfMass(2, t)), occ.getMass(2, t)
            s = np.linalg.norm(C - c, axis=1) + np.abs(np.sqrt(A) - math.sqrt(max(a, 0)))
            k = int(np.argmin(s))
            if s[k] > 1e-2 * (1 + math.sqrt(a)):
                raise MeshingError("The faces of %s could not be found again" % geometry["bodies"][b]["name"])
            out[t] = first + k
    return out


def _plane(gmsh, t):
    """A point and the unit normal of a flat face, ``None`` when it is not flat.  Asked at nine places of the exact surface: a flat face can
    be stored as something else than a plane."""
    lo, hi = gmsh.model.getParametrizationBounds(2, t)
    uv = [lo[0] + a * (hi[0] - lo[0]) if k == 0 else lo[1] + b * (hi[1] - lo[1]) for a in (0, .5, 1) for b in (0, .5, 1) for k in (0, 1)]
    P = np.array(gmsh.model.getValue(2, t, uv), float).reshape(-1, 3)
    n = np.array(gmsh.model.getNormal(t, uv[8:10]), float)
    if not np.linalg.norm(n) > 0:
        return None
    n /= np.linalg.norm(n)
    return (P[4], n) if np.abs((P - P[4]) @ n).max() <= 1e-6 * (1 + np.abs(P).max()) else None


def _on_their_planes(gmsh, seats, read_face) -> list:
    """The bolt seats with their centre and axis exactly on the flat face of the file.  The ones that come in are read off the display
    triangles (single precision) and rounded: a ring 0.00001 mm beside its plane cuts a layer of that thickness into the part, which is
    filled with tetrahedra of no volume ("folded elements" at most sizes, and memory errors in gmsh).

    A seat is moved by rounding only.  One that is further from its face than SEAT_GAP, or whose face is not flat, is refused."""
    tag = {i: t for t, i in read_face.items()}
    out = []
    for s in seats:
        c = np.array(s["centre"], float)
        where = "The ring under the bolt at %s mm" % ", ".join("%.4g" % v for v in c + 0.0)
        t = tag.get(s["face"])
        flat = None if t is None else _plane(gmsh, t)
        if flat is None:
            raise MeshingError("%s does not stand on a flat face. %s" % (where, _HOLD_THE_WALL))
        p, n = flat
        gap = float(np.dot(c - p, n))
        if abs(gap) > SEAT_GAP + 1e-6 * np.abs(c).max():                 # the second part: single precision far from the origin
            raise MeshingError("%s is %.2g mm away from the flat face it belongs to. %s" % (where, abs(gap), _HOLD_THE_WALL))
        out.append({**s, "centre": (c - gap * n).tolist(), "axis": (n if np.dot(n, s["axis"]) >= 0 else -n).tolist()})
    return out


def _map_mesh_faces(gmsh, work, volumes, body_of, read_face, geometry, seats, size):
    """Every outer face of the meshed model -> (face id of the STEP, number of the bolt seat)."""
    if work == "as_read":
        return dict(read_face), {}
    gmsh.model.setCurrent(work)
    occ = gmsh.model.occ
    table = {}
    for t, i in read_face.items():
        f = geometry["faces"][i]
        table.setdefault((f["body"], round(math.sqrt(f["area"]), 2)), []).append(i)
    back = {}
    for t, i in read_face.items():
        back.setdefault(i, t)
    face_of, seat_of, ask = {}, {}, []
    for v in volumes:
        b = body_of[v]
        for d, t in gmsh.model.getBoundary([(3, v)], oriented=False, combined=False):
            up = gmsh.model.getAdjacencies(2, t)[0]
            if len(up) != 1 or t in face_of:                 # inside the bonded assembly: no outer face
                continue
            a, c = occ.getMass(2, t), occ.getCenterOfMass(2, t)
            q = round(math.sqrt(max(a, 0)), 2)
            hit = next((i for k in (q, round(q - .01, 2), round(q + .01, 2)) for i in table.get((b, k), ())
                        if math.dist(geometry["faces"][i]["centre"], c) < 1e-3 * (1 + q)), None)
            if hit is not None:
                face_of[t] = hit
                continue
            _, xyz, _ = gmsh.model.mesh.getNodes(2, t, False)
            pts = np.asarray(xyz).reshape(-1, 3)
            if not len(pts):                                 # a sliver without an inner node: the middle of its triangles
                tri = gmsh.model.mesh.getElementsByType(2, t)[1].reshape(-1, 3)
                pts = np.array([np.mean([gmsh.model.mesh.getNode(int(n))[0] for n in w], axis=0) for w in tri[:5]])
            ask.append((t, b, pts[np.linspace(0, len(pts) - 1, min(5, len(pts))).astype(int)] if len(pts) else np.array([c])))
    gmsh.model.setCurrent("as_read")
    for t, b, pts in ask:
        first, last = geometry["bodies"][b]["faces"]
        votes: dict = {}
        for p in pts:
            best = None
            for i in range(first, last):
                x0, y0, z0, x1, y1, z1 = geometry["faces"][i]["box"]
                m = 0.02 * size + 1e-3
                if not (x0 - m <= p[0] <= x1 + m and y0 - m <= p[1] <= y1 + m and z0 - m <= p[2] <= z1 + m):
                    continue
                try:
                    q, _uv = gmsh.model.getClosestPoint(2, back[i], list(p))
                    dist = math.dist(q, p)
                    if dist < 0.02 * size and not gmsh.model.isInside(2, back[i], list(q)):
                        dist += 0.05 * size
                except Exception:                            # noqa: BLE001
                    continue
                if best is None or dist < best[0]:
                    best = (dist, i)
            if best and best[0] < 0.1 * size:
                votes[best[1]] = votes.get(best[1], 0) + 1
        if votes:
            face_of[t] = max(votes, key=votes.get)
    gmsh.model.setCurrent(work)
    for t, i in face_of.items():
        for k, s in enumerate(seats):
            if s["face"] != i:
                continue
            x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(2, t)
            c, r = np.array(s["centre"]), s["radius"]
            corners = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])
            if np.linalg.norm(corners - c, axis=1).max() <= r * math.sqrt(3) + 1e-2 and np.abs(corners - c).max() <= r + 1e-2:
                seat_of[t] = k
    return face_of, seat_of


def _local_sizes(gmsh, local, read_face, faces, size):
    if read_face is None:
        return
    for t, i in read_face.items():
        if i in local:
            pts = gmsh.model.getBoundary([(2, t)], oriented=False, recursive=True)
            gmsh.model.mesh.setSize(pts, min(local[i], size))


#: the corners a mid node lies between, in gmsh's order
_MID = ((4, 0, 1), (5, 1, 2), (6, 2, 0), (7, 3, 0), (8, 3, 2), (9, 3, 1))


def _straighten(gmsh, volumes, size: float = 0.0, name=str) -> int:
    """A curved edge can fold a small element: the edges of such elements are made straight, nothing else."""
    n = 0
    for _ in range(8):
        et = np.concatenate([gmsh.model.mesh.getElementsByType(11, v)[0] for v in volumes])
        en = np.concatenate([gmsh.model.mesh.getElementsByType(11, v)[1] for v in volumes]).reshape(-1, 10)
        lo = np.asarray(gmsh.model.mesh.getElementQualities(et, "minDetJac"))
        vol = np.asarray(gmsh.model.mesh.getElementQualities(et, "volume"))
        bad = np.where(lo < 0.05 * 6 * np.abs(vol))[0]
        if not len(bad):
            return n
        done = set()
        for w in en[bad]:
            for m, a, b in _MID:
                if int(w[m]) in done:
                    continue
                done.add(int(w[m]))
                p = 0.5 * (np.array(gmsh.model.mesh.getNode(int(w[a]))[0]) + np.array(gmsh.model.mesh.getNode(int(w[b]))[0]))
                gmsh.model.mesh.setNode(int(w[m]), p.tolist(), [])
        n += len(bad)
    last = next(v for v in volumes if np.isin(gmsh.model.mesh.getElementsByType(11, v)[0], et[bad]).any())
    raise MeshingError("The body %s gets folded elements with a size of %g mm" % (name(last), size), neighbours(size))


def _outward(X, T, S):
    """Turn the boundary triangles so that their normal points out of the part."""
    F = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    f = np.sort(T[:, F].reshape(-1, 3), axis=1)
    n = len(X)
    key = f[:, 0] * n * n + f[:, 1] * n + f[:, 2] if n < 2_000_000 else None
    s = np.sort(S[:, :3], axis=1).astype(np.int64)
    ks = s[:, 0] * n * n + s[:, 1] * n + s[:, 2]
    order = np.argsort(key)
    at = np.clip(np.searchsorted(key[order], ks), 0, len(order) - 1)
    el = order[at] // 4
    inner = X[T[el, :4]].mean(axis=1)
    p = X[S[:, :3]]
    nv = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    flip = np.einsum("ij,ij->i", nv, p.mean(axis=1) - inner) < 0
    S = S.copy()
    S[flip] = S[flip][:, [0, 2, 1, 5, 4, 3]]
    return S
