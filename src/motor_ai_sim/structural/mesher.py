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
    """The part cannot be meshed with this size; the text is ours and may be shown."""


def _key(area, c):
    return (round(area, 2), round(c[0], 2), round(c[1], 2), round(c[2], 2))


def build(out_dir: str, geometry: dict, *, size: float, name: str, seats=(), local=None, bond_gap: float = 0.0, threads: int = 1,
          max_nodes: int = 300_000, curvature: int = 14) -> dict:
    """Mesh ``bodies.brep`` of ``out_dir`` and write ``<name>.npz``: nodes, tets (gmsh order turned into ours), body, tris, tri_face
    (the face of the STEP), tri_seat (the number of the bolt seat, -1 elsewhere).

    ``seats`` = ``[{"face": id of the plane, "centre": [x,y,z], "axis": [..], "radius": r}, ...]``; ``local`` = ``{face id: size}``."""
    import gmsh
    from motor_ai_sim.structural.fem import FROM_GMSH
    out = Path(out_dir)
    faces, bodies = geometry["faces"], geometry["bodies"]
    gmsh.initialize(interruptible=False)
    try:
        opt = gmsh.option.setNumber
        opt("General.Terminal", 0); opt("General.NumThreads", max(1, threads))
        gmsh.model.add("as_read")
        occ = gmsh.model.occ
        vols = [e for e in occ.importShapes(str(out / "bodies.brep")) if e[0] == 3]
        occ.synchronize()
        if len(vols) != len(bodies):
            raise MeshingError("The bodies could not be read back (%d of %d)" % (len(vols), len(bodies)))
        read_face = _map_read_faces(gmsh, vols, geometry)                # gmsh face of "as_read" -> face id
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
        opt("Mesh.MeshSizeMax", size); opt("Mesh.MeshSizeMin", size / 8.0)
        opt("Mesh.MeshSizeFromCurvature", curvature); opt("Mesh.MeshSizeExtendFromBoundary", 1)
        opt("Mesh.Algorithm", 6); opt("Mesh.Algorithm3D", 10 if threads > 1 or len(volumes) == 1 else 1)
        opt("Mesh.ElementOrder", 1); opt("Mesh.Optimize", 1)
        if local:
            _local_sizes(gmsh, local, read_face if work == "as_read" else None, faces, size)
        try:
            gmsh.model.mesh.generate(2)
            face_of, seat_of = _map_mesh_faces(gmsh, work, volumes, body_of, read_face, geometry, seats, size)
            gmsh.model.setCurrent(work)
            est = _estimate(gmsh)
            if est > 3.0 * max_nodes:
                raise MeshingError("This size gives about %d thousand nodes; the limit is %d thousand. Choose a coarser mesh" % (est // 1000, max_nodes // 1000))
            gmsh.model.mesh.generate(3)
        except MeshingError:
            raise
        except Exception as ex:                                          # noqa: BLE001 - gmsh's own text names tags nobody knows
            raise MeshingError("The part could not be meshed with a size of %g mm. Try another size, or repair the STEP" % size) from ex
        gmsh.model.mesh.setOrder(2)
        straightened = _straighten(gmsh, volumes)
        nt, xyz, _ = gmsh.model.mesh.getNodes()
        xyz = xyz.reshape(-1, 3)
        place = np.full(int(nt.max()) + 1, -1)
        T, B = [], []
        for v in volumes:
            tets = gmsh.model.mesh.getElementsByType(11, v)[1].reshape(-1, 10)
            if not len(tets):
                raise MeshingError("The body %s got no elements with a size of %g mm" % (bodies[body_of[v]]["name"], size))
            T.append(tets[:, FROM_GMSH]); B.append(np.full(len(tets), body_of[v]))
        T, B = np.concatenate(T).astype(np.int64), np.concatenate(B)
        used = np.unique(T)
        if len(used) > max_nodes:
            raise MeshingError("This size gives %d thousand nodes; the limit is %d thousand. Choose a coarser mesh" % (len(used) // 1000, max_nodes // 1000))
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
        return {"nodes": int(len(X)), "elements": int(len(T)), "size": size, "straightened": straightened, "overlap_mm3": round(overlap, 3),
                "faces_without_elements": sorted({f["id"] for f in faces} - set(SF.tolist()))}
    finally:
        gmsh.finalize()


def _estimate(gmsh) -> int:
    n = len(gmsh.model.mesh.getNodes()[0])
    return int(n * 4)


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


def _straighten(gmsh, volumes) -> int:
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
    raise MeshingError("The mesh has folded elements. Try another size")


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
