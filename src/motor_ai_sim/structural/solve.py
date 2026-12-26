"""One set-up on one mesh: the static load cases, the natural modes, the reactions and the stress numbers."""
from __future__ import annotations

import math
import time

import numpy as np
import scipy.sparse as sp

from motor_ai_sim.structural import fem
from motor_ai_sim.structural import setup as _setup
from motor_ai_sim.structural.constraints import Reduction, RigidLink, free_movements, rigid_rows
from motor_ai_sim.structural.linsolve import Factor, NotPositive

G = 9806.65            # mm/s²
_AXES = "XYZ"
_I3 = np.eye(3)


class SolveError(ValueError):
    """The text is ours and may be shown."""


def spread(mesh, sel, point) -> sp.csc_matrix:
    """(3n, 6): the nodal forces of a unit force / unit moment (N, N·mm) at ``point``, spread over the triangles ``sel`` so that the
    traction is constant plus a turn about the middle of the area.  Its transpose is the mean movement of the area seen at ``point``."""
    s = fem.surface(mesh, sel)
    if not s.area > 0:
        raise SolveError("A picked face has no area on the mesh")
    c = np.einsum("kq,kqi->i", s.w, s.x) / s.area
    r = s.x - c
    J = np.einsum("kq,kq->", s.w, (r ** 2).sum(-1)) * _I3 - np.einsum("kq,kqi,kqj->ij", s.w, r, r)
    Ji = np.linalg.pinv(J, rcond=1e-10)
    cols = []
    for i in range(6):
        F, M = np.eye(6)[i, :3], np.eye(6)[i, 3:]
        M = M + np.cross(np.asarray(point, float) - c, F)
        cols.append(s.nodal(mesh.n, F / s.area + np.cross(Ji @ M, r)).ravel())
    return sp.csc_matrix(np.column_stack(cols))


_FACES = np.array([[0, 2, 1, 6, 5, 4], [0, 1, 3, 4, 8, 7], [1, 2, 3, 5, 9, 8], [0, 3, 2, 7, 9, 6]])


def interfaces(mesh):
    """The triangles where two bodies touch: ``(tris6 (k,6), body pair (k,2) with the lower body first)``."""
    f = mesh.tets[:, _FACES].reshape(-1, 6)
    k = np.sort(f[:, :3], axis=1).astype(np.int64)
    key = (k[:, 0] * mesh.n + k[:, 1]) * mesh.n + k[:, 2]
    o = np.argsort(key, kind="stable")
    same = np.where(key[o][1:] == key[o][:-1])[0]
    a, b = o[same], o[same + 1]
    ba, bb = mesh.body[a // 4], mesh.body[b // 4]
    m = ba != bb
    first = np.where(ba[m] < bb[m], a[m], b[m])
    return f[first], np.sort(np.column_stack([ba[m], bb[m]]), axis=1)


def split(mesh, joints, names):
    """Give the bodies of every elastic joint their own points on the common face.  Returns ``(mesh, [(tris a, tris b), ...])``.

    At a point where several bodies meet, bodies that are bonded to each other keep one common point; only what is separated by joints
    alone is taken apart."""
    if not joints:
        return mesh, []
    tris, pair = interfaces(mesh)
    B = int(mesh.body.max()) + 1
    apart = {tuple(sorted((j["a"], j["b"]))) for j in joints}
    bonded = [tuple(p) for p in np.unique(pair, axis=0).tolist() if tuple(p) not in apart]
    sides = []
    for j in joints:
        lo, hi = sorted((j["a"], j["b"]))
        m = (pair[:, 0] == lo) & (pair[:, 1] == hi)
        if not m.any():
            raise SolveError("%s: %s and %s do not touch" % (j["name"], names[j["a"]], names[j["b"]]))
        sides.append((tris[m], lo, hi))
    on_joint = np.zeros(mesh.n, bool)
    for t, _lo, _hi in sides:
        on_joint[t] = True
    key = mesh.tets.astype(np.int64) * B + mesh.body[:, None]
    inc = np.unique(key[on_joint[mesh.tets]])                            # every (point, body) on a joint
    node, body = inc // B, inc % B
    start = np.r_[0, np.where(np.diff(node))[0] + 1, len(node)]
    place, copies, groups, n = np.empty(len(inc), np.int64), [], {}, mesh.n
    for a, b in zip(start[:-1], start[1:]):
        have = tuple(body[a:b].tolist())
        if have not in groups:
            top = {c: c for c in have}
            for _ in have:
                for x, y in bonded:
                    if x in top and y in top:
                        top[x] = top[y] = min(top[x], top[y])
            groups[have] = [sorted(set(top.values())).index(top[c]) for c in have]
        new = {0: int(node[a])}
        for i, g in enumerate(groups[have]):
            if g not in new:
                new[g] = n
                copies.append(node[a]); n += 1
            place[a + i] = new[g]

    def moved(points, bodies):
        k = points.astype(np.int64) * B + bodies
        i = np.clip(np.searchsorted(inc, k), 0, len(inc) - 1)
        return np.where(inc[i] == k, place[i], points)

    nodes = np.vstack([mesh.nodes, mesh.nodes[np.array(copies, int)]]) if copies else mesh.nodes
    out = fem.TetMesh(nodes, moved(mesh.tets, mesh.body[:, None]), mesh.body, moved(mesh.tris, tri_body(mesh)[:, None]), mesh.tri_face)
    return out, [(moved(t, np.full((len(t), 1), lo)), moved(t, np.full((len(t), 1), hi))) for t, lo, hi in sides]


def tri_body(mesh):
    """The body every outer triangle belongs to."""
    f = np.sort(mesh.tets[:, _FACES[:, :3]].reshape(-1, 3), axis=1).astype(np.int64)
    s = np.sort(mesh.tris[:, :3], axis=1).astype(np.int64)
    n = mesh.n
    kf, ks = (f[:, 0] * n + f[:, 1]) * n + f[:, 2], (s[:, 0] * n + s[:, 1]) * n + s[:, 2]
    o = np.argsort(kf)
    return mesh.body[o[np.clip(np.searchsorted(kf[o], ks), 0, len(o) - 1)] // 4]


class Problem:
    """Everything that is common to the load cases and the modes.  ``clear`` mm around supports and rigid joints is left out of the
    averaged stress: at such an ideal edge the stress has no end."""

    def __init__(self, mesh, tri_seat, setup, geometry, seats=(), *, clear=0.0):
        self.setup, self.geometry = setup, geometry
        self.names = [b["name"] for b in geometry["bodies"]]
        self.mats = [fem.Material(**b["material"]) for b in setup["bodies"]]
        self.time = {}
        t = time.time()
        mesh, self.joint_tris = split(mesh, setup.get("joints") or [], self.names)
        self.mesh = mesh
        self.check = fem.check_mesh(mesh)
        self.vol = self.check["element_volume"]
        X = mesh.nodes

        held, elastic, self.support_of, rollers = [], [], [], []
        for i, s in enumerate(setup["supports"]):
            sel, holes = self._support_faces(i, s, tri_seat, seats)
            nodes = np.unique(mesh.tris[sel])
            self.support_of.append((i, nodes, holes))
            if "k" in s:
                elastic.append((i, sel, np.asarray(s["k"], float)))
            elif s["kind"] == "roller":
                rollers.append((len(held), sel))
                held.append((nodes, _normals(mesh, sel)[nodes]))
            elif s["kind"] == "slide":
                d = np.asarray(s["free"], float)
                _, v = np.linalg.eigh(np.outer(d, d))
                held.append((nodes, np.tile(v[:, :2].T, (len(nodes), 1, 1))))
            else:
                held.append((nodes, np.tile(_I3, (len(nodes), 1, 1))))

        links, self.rigid, self.soft = [], [], []
        for m in setup["masses"]:
            sel = self.on(m["faces"])
            if not len(sel):
                raise SolveError("%s: the picked faces have no elements on this mesh" % m["name"])
            Mr = np.diag([m["kg"] * 1e-3] * 3 + [j * 1e3 for j in m["inertia"]])
            c = np.asarray(m["centre"], float)
            if m["link"] == "rigid":
                self.rigid.append((len(links), Mr, c, m))
                links.append(RigidLink(np.unique(mesh.tris[sel]), c))
            else:
                self.soft.append((spread(mesh, sel, c), Mr, c, m))
        self._held_check(held, elastic, links)
        try:
            self.red = Reduction(X, held, links)
        except ValueError as ex:
            raise SolveError(str(ex)) from ex
        if self.red.nq == 0:
            raise SolveError("Every point of the part is held: nothing can move")
        K, self.M = fem.assemble(mesh, self.mats, mass=bool(setup["modes"]))
        K = sp.csr_matrix(K)
        self.springs = {i: _foundation(mesh, sel, k) for i, sel, k in elastic}
        for S in self.springs.values():
            K = K + S
        self.joint_k = [_joint(mesh, a, b, np.asarray(j["k"], float)) for (a, b), j in zip(self.joint_tris, setup.get("joints") or [])]
        for J in self.joint_k:
            K = K + J
        self.K = K
        self.weights = fem.consistent_mass_vector(mesh, self.mats)
        edges = _edges(mesh)
        self.bonds, self.sharp = _bonds(mesh), _sharp(mesh, edges)
        self.time["assembly"] = time.time() - t
        self.Kr = self.red.reduce(self.K)
        try:
            self.F = Factor(self.Kr)
        except NotPositive:
            raise SolveError("Something can still move: check that the supports hold every body in every direction")
        self.time["factor"] = self.F.seconds
        flat = np.concatenate([sel for _i, sel in rollers]) if rollers else np.zeros(0, int)
        rims = {i: _roller_rim(edges, sel, flat, len(mesh.tris)) for i, sel in rollers}
        edge = [rims.get(i, h[0]) for i, h in enumerate(held)] + [l.nodes for l in links] + [n for i, n, _h in self.support_of if i in self.springs]
        self.far = np.ones(mesh.n, bool)
        if sum(map(len, edge)) and clear > 0:
            from scipy.spatial import cKDTree
            d, _ = cKDTree(X[np.unique(np.concatenate(edge))]).query(X, distance_upper_bound=clear)
            self.far = ~np.isfinite(d)

    def on(self, faces):
        return np.where(np.isin(self.mesh.tri_face, faces))[0]

    def _acts_on(self, l):
        """The triangles a load acts on.  A face between two joined bodies is no outer face any more: a load put there would act on nothing (or
        on the rest of the picked faces only) without a word, so it is refused."""
        sel, rows = self.on(l["faces"]), self.geometry["faces"]
        gone = [i for i in l["faces"] if i < len(rows) and i not in set(self.mesh.tri_face[sel].tolist())]
        if not len(sel) or sum(rows[i]["area"] for i in gone) > 0.01 * sum(rows[i]["area"] for i in l["faces"] if i < len(rows)):
            raise SolveError("%s: a picked face lies between two bodies that touch, so nothing can act on it. Pick outer faces only" % l["name"])
        return sel

    # -- supports -------------------------------------------------------------------------------------------------------------
    def _support_faces(self, i, s, tri_seat, seats):
        """The triangles of a support and, for bolts, the points of every single hole."""
        holes = []
        if s["kind"] == "bolts":
            parts = []
            for group in _setup.holes(s, self.geometry):
                sel = np.zeros(0, int)
                if s["hold"] != "wall":
                    mine = [k for k, q in enumerate(seats) if q["support"] == i and q["hole"] == group[0]]
                    sel = np.where(np.isin(tri_seat, mine))[0]
                    if not len(sel):
                        raise SolveError("%s: the seat ring of a hole was not found on the mesh" % s["name"])
                if s["hold"] != "seat":
                    sel = np.union1d(sel, self.on(group))
                parts.append(sel)
                holes.append(np.unique(self.mesh.tris[sel]))
            sel = np.unique(np.concatenate(parts))
        else:
            sel = self.on(s["faces"])
        if not len(sel):
            raise SolveError("%s: the picked faces have no elements on this mesh" % s["name"])
        return sel, holes

    def _held_check(self, held, elastic, links):
        """Refuse a part that can still move, and say which body and how."""
        from scipy.sparse.csgraph import connected_components
        t, n = self.mesh.tets, self.mesh.n
        rows, cols = [np.repeat(t[:, 0], 9)], [t[:, 1:].ravel()]
        for l in links:
            rows.append(np.full(len(l.nodes), l.nodes[0])); cols.append(np.asarray(l.nodes))
        for (a, b), j in zip(self.joint_tris, self.setup.get("joints") or []):
            if all(j["k"]):
                rows.append(a.ravel()); cols.append(b.ravel())
        r, c = np.concatenate(rows), np.concatenate(cols)
        _, comp = connected_components(sp.coo_matrix((np.ones(len(r)), (r, c)), shape=(n, n)), directed=False)
        soft = []
        for _i, sel, kk in elastic:
            nodes = np.unique(self.mesh.tris[sel])
            soft.append((nodes, np.tile(_I3[kk > 0], (len(nodes), 1, 1))))
        for (a, b), j in zip(self.joint_tris, self.setup.get("joints") or []):
            if any(j["k"]) and not all(j["k"]):                       # holds in some directions only: counted for both sides
                d = _I3[np.asarray(j["k"]) > 0]
                for side in (a, b):
                    nodes = np.unique(side)
                    soft.append((nodes, np.tile(d, (len(nodes), 1, 1))))
        free = free_movements(self.mesh.nodes, comp, held, soft, float(self.geometry["diagonal"]) / 2)
        if not free:
            return
        c0, v, _ref = free[0]
        body = self.names[int(self.mesh.body[comp[t[:, 0]] == c0][0])]
        if len([f for f in free if f[0] == c0]) >= 6:
            raise SolveError("Nothing holds the body %s: it is joined to no other body and has no support" % body)
        j = int(np.argmax(np.abs(v)))
        how = "move along %s" % _AXES[j] if j < 3 else "turn about %s" % _AXES[j - 3]
        raise SolveError("The body %s can still %s: add a support that takes it" % (body, how))

    # -- loads ----------------------------------------------------------------------------------------------------------------
    def load(self, case):
        """``(nodal forces, forces on the unknowns, total force and moment about the origin, dT per body)`` of one load case."""
        mesh = self.mesh
        f, extra = np.zeros(3 * mesh.n), np.zeros(self.red.nq)
        total, dT = np.zeros(6), np.zeros(len(self.mats))
        for l in self.setup["loads"]:
            if l["case"] and l["case"] != case:
                continue
            if l["kind"] in ("force", "torque"):
                sel = self._acts_on(l)
                s = fem.surface(mesh, sel)
                c = np.einsum("kq,kqi->i", s.w, s.x) / max(s.area, 1e-300)
                v = np.asarray(l["vector"], float)
                f += spread(mesh, sel, c) @ (np.r_[v, 0, 0, 0] if l["kind"] == "force" else np.r_[0, 0, 0, v * 1000.0])
            elif l["kind"] == "pressure":
                s = fem.surface(mesh, self._acts_on(l))
                f += s.nodal(mesh.n, -l["mpa"] * s.normal).ravel()
            elif l["kind"] == "g":
                a = np.asarray(l["vector"], float) * G
                f += (self.weights[:, None] * a).ravel()
                for i, Mr, c, _m in self.rigid:
                    extra[self.red.link_dofs(i)[:3]] += Mr[0, 0] * a
                    total += np.r_[Mr[0, 0] * a, np.cross(c, Mr[0, 0] * a)]
                for D, Mr, _c, _m in self.soft:
                    f += D[:, :3] @ (Mr[0, 0] * a)
            else:
                for b in l.get("bodies", range(len(self.mats))):
                    dT[b] += l["dT"]
        F = f.reshape(-1, 3)
        total += np.r_[F.sum(axis=0), np.cross(mesh.nodes, F).sum(axis=0)]
        if dT.any():
            f = f + fem.thermal_load(mesh, self.mats, dT)
        return f, self.red.T.T @ f + extra, total, dT

    def static(self):
        """One dict per load case."""
        cases = self.setup["cases"] or (["Loads"] if self.setup["loads"] else [])
        if not cases:
            return []
        t = time.time()
        rows = [self.load(c) for c in cases]
        B = np.column_stack([r[1] for r in rows])
        Q = self.F.solve(B)
        res = np.abs(self.Kr @ Q - B).max(axis=0) / np.maximum(np.abs(B).max(axis=0), 1e-300)
        out = []
        for k, c in enumerate(cases):
            f, _b, total, dT = rows[k]
            u = self.red.T @ Q[:, k]
            out.append({"case": c, "u": u, "q": Q[:, k], "dT": dT, "residual": float(res[k]), **self._balance(u, f, total)})
        self.time["static"] = time.time() - t
        return out

    def _balance(self, u, f, total):
        """What every support, bolt and joint carries, and how well the supports balance what is put on."""
        X = self.mesh.nodes
        r = (self.K @ u - f).reshape(-1, 3)                             # what the held points take
        held = np.zeros(self.mesh.n, bool); held[self.red.held_nodes] = True
        taken = np.zeros(self.mesh.n, bool)
        R, rows = np.zeros(6), []

        def resultant(nodes, F):
            q = np.r_[F.sum(axis=0), np.cross(X[nodes], F).sum(axis=0)]
            c = X[nodes].mean(axis=0) if len(nodes) else np.zeros(3)
            return q, {"force": _round(q[:3], 4), "moment": _round((q[3:] - np.cross(c, q[:3])) / 1000, 5), "point": _round(c, 3)}

        for i, nodes, holes in self.support_of:
            s = self.setup["supports"][i]
            if i in self.springs:
                src, m = -(self.springs[i] @ u).reshape(-1, 3), nodes
            else:
                src, m = r, nodes[held[nodes] & ~taken[nodes]]
                taken[m] = True
            q, row = resultant(m, src[m])
            R += q
            if holes:
                row["holes"] = [resultant(h, src[h])[1] for h in holes]
            rows.append({"support": s["name"], **row})
        joints = []
        for (a, _b), J, j in zip(self.joint_tris, self.joint_k, self.setup.get("joints") or []):
            n = np.unique(a)
            joints.append({"joint": j["name"], **resultant(n, (J @ u).reshape(-1, 3)[n])[1]})
        L = float(np.abs(X).max()) or 1.0
        inner = float(np.linalg.norm(np.asarray(f).reshape(-1, 3), axis=1).sum())   # heat alone puts nothing on the part from outside: measured against the forces inside it
        scale = max(float(np.linalg.norm(total[:3])), float(np.linalg.norm(total[3:])) / L, 1e-3 * inner, 1e-12)
        err = max(float(np.linalg.norm(R[:3] + total[:3])), float(np.linalg.norm(R[3:] + total[3:])) / L) / scale
        return {"reactions": rows, "joints": joints, "balance": err,
                "applied": {"force": _round(total[:3], 4), "moment": _round(total[3:] / 1000, 5)}}

    # -- stress ---------------------------------------------------------------------------------------------------------------
    def stresses(self, u, dT, hot_volume):
        """Per body, away from supports and rigid joints: ``stress`` (the mean of the elements around a point) with its place and ``edge``; the
        highest averaged value and the highest single value anywhere.  The value at the points is used, not the mean of an element: a coarse
        element across a bent wall would hide the stress at its surface.

        Beside a hole or a fillet the stress has an end: there ``stress`` is the highest value.  At a sharp inner edge it has none, it grows with
        every finer mesh: there it is the value that only the hottest ``hot_volume`` mm³ exceed, and ``edge`` says so.  The larger of the two
        counts."""
        m = self.mesh
        s = fem.stress(m, self.mats, u, dT if np.any(dT) else None)
        val, node, body, inv = fem.nodal_average(m, s, self.vol)
        vm_node, vm_corner = fem.von_mises(val), fem.von_mises(s)
        share = np.bincount(inv.ravel(), weights=np.repeat(self.vol / 4, 4))
        rows = []
        for b in range(len(self.mats)):
            i = np.where(m.body == b)[0]
            e = np.where((body == b) & self.far[node])[0]
            row = {"body": b, "stress": None, "at": None, "edge": False}
            if len(e):
                o = e[np.argsort(-vm_node[e])]
                k = min(int(np.searchsorted(np.cumsum(share[o]), min(hot_volume, 0.01 * self.vol[i].sum()))), len(o) - 1)
                smooth = o[~self.sharp[node[o]]][:1]
                row["edge"] = not len(smooth) or bool(vm_node[o[k]] > vm_node[smooth[0]] * (1 + 1e-9))
                top = o[0] if row["edge"] else smooth[0]
                row["stress"], row["at"] = float(vm_node[o[k]] if row["edge"] else vm_node[top]), _round(m.nodes[node[top]], 3)
            row["nodal"] = float(vm_node[body == b].max())
            c = np.unravel_index(int(np.argmax(vm_corner[i])), (len(i), 4))
            row["peak"], row["peak_at"] = float(vm_corner[i][c]), _round(m.nodes[m.tets[i[c[0]], c[1]]], 3)
            y = self.mats[b].yield_mpa
            row["safety"] = y / row["stress"] if y and row["stress"] else None
            row["safety_peak"] = y / row["peak"] if y and row["peak"] else None
            rows.append(row)
        return {"bodies": rows, "vm": vm_node, "node": node, "body": body, "tensor": val}

    # -- bodies that touch ----------------------------------------------------------------------------------------------------
    def apart(self):
        """The bodies in groups that hang together (by a common face, a joint with a stiffness, or one rigid mass); one group = one piece."""
        top = list(range(len(self.mats)))

        def root(i):
            while top[i] != i:
                i = top[i]
            return i
        pairs = [tuple(p) for p in self.bonds] + [(j["a"], j["b"]) for j in self.setup.get("joints") or [] if any(j["k"])]
        owner = tri_body(self.mesh)
        for m in self.setup["masses"]:
            if m["link"] == "rigid":
                b = np.unique(owner[self.on(m["faces"])]).tolist()
                pairs += list(zip(b, b[1:]))
        for a, b in pairs:
            top[root(a)] = root(b)
        out: dict = {}
        for i in range(len(top)):
            out.setdefault(root(i), []).append(i)
        return sorted(out.values())

    def _across(self, a, nodes, u, dT):
        """The nodal forces the body ``a`` passes on through ``nodes``: they balance the loads exactly, averaged stresses do not."""
        m = self.mesh
        on = np.zeros(m.n, bool)
        on[nodes] = True
        e = np.where((m.body == a) & on[m.tets].any(axis=1))[0]
        sub = fem.TetMesh(m.nodes, m.tets[e], m.body[e], m.tris[:0])
        dN = fem.dshape(fem.QP4)
        det, inv = fem.det_inv(fem.jacobians(sub.nodes, sub.tets, dN))
        G = np.einsum("qaj,mqji->mqai", dN, inv, optimize=True)
        sg = np.einsum("qc,mck->mqk", np.column_stack([1 - fem.QP4.sum(axis=1), fem.QP4]), fem.stress(sub, self.mats, u, dT), optimize=True)
        full = sg[..., [[0, 3, 5], [3, 1, 4], [5, 4, 2]]]
        f = np.zeros((m.n, 3))
        np.add.at(f, sub.tets, np.einsum("mq,mqai,mqij->maj", det * fem.QW4, G, full, optimize=True))
        return f

    def pulls(self, s, u, dT):
        """What the common face of every two bonded bodies carries across it: a real contact without glue or bolts opens where it is pulled.

        ``pull_n`` / ``press_n`` = the pulling and the pressing part of the force (N), ``pull_area`` = the share of the area that is pulled,
        ``pull_mpa`` = the mean over that part (the rim is a sharp edge, its own value has no end), ``opens`` = more than noise."""
        n, key = self.mesh.n, s["body"].astype(np.int64) * self.mesh.n + s["node"]
        order = np.argsort(key)
        out, most = [], float(s["vm"].max()) if len(s["vm"]) else 0.0
        for (a, b), tris in self.bonds.items():
            srf = fem.surface(fem.TetMesh(self.mesh.nodes, self.mesh.tets, self.mesh.body, tris), np.arange(len(tris)))
            area = srf.w.sum(axis=1)
            nv = np.einsum("kq,kqi->ki", srf.w, srf.normal) / area[:, None]
            T = sum(s["tensor"][order[np.searchsorted(key[order], q * n + tris[:, :3].astype(np.int64))]] for q in (a, b)) / 2          # (k,3,6)
            x, y, z = nv[:, None, 0], nv[:, None, 1], nv[:, None, 2]
            p = T[..., 0] * x * x + T[..., 1] * y * y + T[..., 2] * z * z + 2 * (T[..., 3] * x * y + T[..., 4] * y * z + T[..., 5] * z * x)
            w = np.repeat(area / 3, 3); p = p.ravel()
            nodes, normal = np.unique(tris), np.zeros((n, 3))
            np.add.at(normal, tris.ravel(), np.repeat(nv * area[:, None], 6, axis=0))
            f = self._across(a, nodes, u, dT if np.any(dT) else None)[nodes]
            across = np.einsum("ij,ij->i", f, normal[nodes] / np.maximum(np.linalg.norm(normal[nodes], axis=1), 1e-300)[:, None])
            pull, press = float(np.maximum(across, 0).sum()), float(np.maximum(-across, 0).sum())
            part = float(w[p > 0].sum())
            mean = pull / part if part > 0 else 0.0
            out.append({"a": int(a), "b": int(b), "area": float(w.sum()), "pull_n": pull, "press_n": press, "pull_mpa": mean,
                        "pull_area": part / float(w.sum()), "opens": bool(pull > 0.05 * (pull + press) and mean > 1e-3 * most and mean > 1e-6)})
        return out

    # -- mass -----------------------------------------------------------------------------------------------------------------
    def mass(self):
        """Total mass (t), centre and inertia about the centre of everything: bodies and remote masses."""
        w, X = self.weights, self.mesh.nodes
        lumps = [(m, c) for _i, m, c, _r in self.rigid] + [(m, c) for _d, m, c, _r in self.soft]
        total = float(w.sum() + sum(m[0, 0] for m, _c in lumps))
        if total <= 0:
            return 0.0, np.zeros(3), np.zeros((3, 3)), lumps
        c = (w @ X + sum((m[0, 0] * p for m, p in lumps), np.zeros(3))) / total
        d = X - c
        J = (w @ (d ** 2).sum(axis=1)) * _I3 - np.einsum("n,ni,nj->ij", w, d, d)
        for m, p in lumps:
            q = p - c
            J = J + m[3:, 3:] + m[0, 0] * ((q @ q) * _I3 - np.outer(q, q))
        return total, c, J, lumps

    # -- natural modes --------------------------------------------------------------------------------------------------------
    def modes(self, count, tol=1e-6):
        """The first ``count`` modes: Hz, shape (3n), and how much of the mass each one moves along and about X, Y, Z."""
        import scipy.sparse.linalg as sla
        from scipy.linalg import block_diag
        if not count:
            return []
        t = time.time()
        add = sp.lil_matrix((self.red.nq, self.red.nq))
        for i, m, _c, _r in self.rigid:
            d = self.red.link_dofs(i)
            for a in range(6):
                add[d[a], d[a]] = m[a, a]
        Mr = sp.csr_matrix(self.red.reduce(self.M) + add.tocsr())
        low = [(sp.csc_matrix(self.red.T.T @ D), m) for D, m, _c, _r in self.soft]

        def mass(x):
            y = Mr @ x
            for D, m in low:
                y = y + D @ (m @ (D.T @ x))
            return y

        n = self.red.nq
        count = min(count, n - 2)
        op = sla.LinearOperator((n, n), matvec=mass, matmat=mass, dtype=float)
        start = np.random.default_rng(7).standard_normal(n)

        def modes_at(shift, solve, tol):
            inv = sla.LinearOperator((n, n), matvec=lambda x: solve(np.asarray(x).ravel()), dtype=float)
            try:
                val, vec = sla.eigsh(self.Kr, k=count, M=op, sigma=-shift, OPinv=inv, ncv=min(n - 1, max(2 * count + 8, 20)), tol=tol, v0=start)
            except sla.ArpackNoConvergence as ex:
                raise SolveError("The natural modes did not converge on this mesh") from ex
            o = np.argsort(val)
            val, vec = val[o], vec[:, o]
            err = []
            for v, q in zip(val, vec.T):
                Kq, Mq = self.Kr @ q, mass(q)
                err.append(float(np.linalg.norm(Kq - v * Mq) / max(np.linalg.norm(Kq) + shift * np.linalg.norm(Mq), 1e-300)))
            return val, vec, err
        val, vec, err = modes_at(0.0, self.F.solve, tol)
        if max(err) > 1e-3:
            # a part on very soft springs: K alone is nearly singular and its factor has no digits left for the modes of the part itself, which
            # then come out as frequencies that do not exist.  K + shift·M has them.
            shift = 0.1 * max(float(np.max(np.abs(val))), 1.0)
            F = Factor(sp.csr_matrix(self.Kr + shift * Mr))
            try:
                solve = F.solve
                if low:
                    D, m = sp.hstack([d for d, _m in low]).toarray(), shift * block_diag(*[m for _d, m in low])
                    Y = F.solve(D)
                    W = np.linalg.solve(np.eye(len(m)) + m @ (D.T @ Y), m)

                    def solve(b):
                        x = F.solve(b)
                        return x - Y @ (W @ (D.T @ x))
                val, vec, err = modes_at(shift, solve, 1e-10)
            finally:
                F.free()
            if max(err) > 1e-3:
                raise SolveError("The natural modes cannot be computed exactly enough: a support or a joint is too soft or too stiff against the parts")
        total, centre, _J, lumps = self.mass()
        R = rigid_rows(self.mesh.nodes, centre).reshape(-1, 6)
        MR = np.asarray(self.M @ R)
        full = np.einsum("ij,ij->j", R, MR) + sum((np.einsum("ij,ij->j", B, m @ B) for m, B in ((m, _rigid6(c, centre)) for m, c in lumps)), np.zeros(6))
        out = []
        for k in range(count):
            q = vec[:, k]
            u = self.red.T @ q
            gen = float(q @ mass(q))
            L = MR.T @ u
            for i, m, c, _r in self.rigid:
                L = L + _rigid6(c, centre).T @ (m @ q[self.red.link_dofs(i)])
            for D, m, c, _r in self.soft:
                L = L + _rigid6(c, centre).T @ (m @ (D.T @ u))
            peak = float(np.linalg.norm(u.reshape(-1, 3), axis=1).max())
            out.append({"hz": math.sqrt(max(val[k], 0.0)) / 2 / math.pi, "share": _round(L ** 2 / gen / np.maximum(full, 1e-300), 4),
                        "shape": u / max(peak, 1e-300), "error": err[k]})
        self.time["modes"] = time.time() - t
        return out

    def free(self):
        self.F.free()


def _round(v, n):
    return [round(float(x), n) for x in v]


def _rigid6(point, centre):
    B = np.zeros((6, 6))
    B[:3] = rigid_rows(np.asarray(point, float)[None], centre)[0]
    B[3:, 3:] = _I3
    return B


def _bonds(mesh):
    """The faces two bodies have in common, by pair (lower body first), turned out of the lower body."""
    if not len(mesh.body) or not mesh.body.max():
        return {}
    tris, pair = interfaces(mesh)
    return {(int(a), int(b)): tris[(pair[:, 0] == a) & (pair[:, 1] == b)] for a, b in np.unique(pair, axis=0)}


#: two faces that meet at an inner edge at more than this (degrees) make a sharp edge; a rounded surface does not turn between two curved triangles
SHARP_DEG = 25.0


def _edges(mesh):
    """The edges between two outer triangles: ``(nodes (n,3) corner corner middle, triangle a, triangle b, cosine between the normals, inner)``;
    ``inner`` = the material goes more than half round the edge."""
    if not len(mesh.tris):
        z = np.zeros(0, int)
        return np.zeros((0, 3), int), z, z, np.zeros(0), np.zeros(0, bool)
    d = fem.tri_dshape(np.array([[.5, 0], [.5, .5], [0, .5]]))
    g = np.einsum("kai,qaj->kqij", mesh.nodes[mesh.tris], d, optimize=True)
    nv = np.cross(g[..., 0], g[..., 1])
    nv = (nv / np.maximum(np.linalg.norm(nv, axis=-1), 1e-300)[..., None]).reshape(-1, 3)              # the normal in the middle of every side
    inward = (mesh.nodes[mesh.tris[:, [2, 0, 1]]] - mesh.nodes[mesh.tris[:, 3:]]).reshape(-1, 3)      # from there to the corner across
    e = np.sort(mesh.tris[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1).astype(np.int64)
    key = e[:, 0] * mesh.n + e[:, 1]
    o = np.argsort(key, kind="stable")
    i = np.where(key[o][1:] == key[o][:-1])[0]
    a, b = o[i], o[i + 1]
    inner = (np.einsum("ij,ij->i", nv[a], inward[b]) > 0) & (np.einsum("ij,ij->i", nv[b], inward[a]) > 0)
    return np.column_stack([e[a], mesh.tris[:, 3:].ravel()[a]]), a // 3, b // 3, np.einsum("ij,ij->i", nv[a], nv[b]), inner


def _sharp(mesh, edges):
    """The points at a sharp inner edge and those of the elements around it: the stress has no end there.  Outer edges are harmless."""
    nodes, _a, _b, turn, inner = edges
    on = np.zeros(mesh.n, bool)
    on[nodes[(turn < math.cos(math.radians(SHARP_DEG))) & inner, :2].ravel()] = True
    out = np.zeros(mesh.n, bool)
    out[mesh.tets[on[mesh.tets[:, :4]].any(axis=1)].ravel()] = True
    return out


def _roller_rim(edges, sel, rollers, n_tris):
    """The points where a roller makes a stress without an end: where it stops on a face that goes on, or at an angle above a right one.  Over the
    rest of the roller the stress is the true one: on a plane of symmetry lies the hottest place of a hole that was cut in half."""
    nodes, a, b, turn, inner = edges
    this, other = np.zeros(n_tris, bool), np.zeros(n_tris, bool)
    this[sel] = True; other[rollers] = True
    rim = (this[a] != this[b]) & (inner | (~(other[a] & other[b]) & (turn > math.cos(math.radians(85.0)))))
    return np.unique(nodes[rim])


def _normals(mesh, sel):
    """One direction per node of a face (area-weighted), unit length."""
    s = fem.surface(mesh, sel)
    v = np.zeros((mesh.n, 3))
    np.add.at(v, s.tris, np.repeat(np.einsum("kq,kqi->ki", s.w, s.normal)[:, None], 6, axis=1))
    return v / np.maximum(np.linalg.norm(v, axis=1), 1e-300)[:, None]


def _area_matrix(mesh, tris):
    """∫ Na Nb dA / A per triangle, with the row and column nodes."""
    s = fem.surface(fem.TetMesh(mesh.nodes, mesh.tets, mesh.body, tris), np.arange(len(tris)))
    return np.einsum("kq,qa,qb->kab", s.w, s.N, s.N) / s.area


def _coupled(n, W, rows, cols, k):
    """``W`` (k,6,6) between the points ``rows`` and ``cols``, times the stiffness of each direction."""
    i = np.repeat(rows[:, :, None], 6, axis=2).ravel()
    j = np.repeat(cols[:, None, :], 6, axis=1).ravel()
    out = sp.csr_matrix((3 * n, 3 * n))
    for a in range(3):
        if k[a]:
            out = out + sp.csr_matrix((W.ravel() * k[a], (3 * i + a, 3 * j + a)), shape=out.shape)
    return out


def _foundation(mesh, sel, k):
    """The face on springs: ``k`` N/mm in X, Y, Z for the whole area together, spread evenly."""
    t = mesh.tris[sel]
    return _coupled(mesh.n, _area_matrix(mesh, t), t, t, k)


def _joint(mesh, a, b, k):
    """Two faces on springs against each other."""
    W = _area_matrix(mesh, a)
    n = mesh.n
    return _coupled(n, W, a, a, k) + _coupled(n, W, b, b, k) - _coupled(n, W, a, b, k) - _coupled(n, W, b, a, k)
