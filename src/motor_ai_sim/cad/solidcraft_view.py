"""The 3-D view of a SolidCraft model: the assembly of its GLB with the lighter meshes of its OBJ.

SolidCraft writes a GLB with one fine mesh accuracy only: a motor with round wire has 7 million triangles on the screen, too
many for a phone.  The accuracy of an OBJ can be chosen.  So the parts, their names, places and colours come from the GLB
(equal parts share one mesh there) and the meshes from OBJ files: ``fine`` for the parts, ``coarse`` for bodies below
``SMALL_MM3`` (the wires).  A body with several colours keeps the meshes of the GLB, one per colour: the OBJ does not say which
triangle has which colour.  The result is in mm with Z up, one node per body with ``family``, ``label`` and ``path`` as
``production.step_glb`` writes them.

  python -m motor_ai_sim.cad.solidcraft_view a.glb view.glb --fine a005.obj --coarse a01.obj
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

import numpy as np

SMALL_MM3 = 20.0
#: a body of the OBJ belongs to a node of the GLB when the corners of their boxes agree; both are meshes of one exact body
SAME_BOX_MM = 0.25
_JSON, _BIN = 0x4E4F534A, 0x004E4942
_KINDS = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}


class ViewError(ValueError):
    pass


def read_glb(data: bytes) -> tuple[dict, bytes]:
    if len(data) < 20 or data[:4] != b"glTF":
        raise ViewError("not a GLB file")
    n = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + n]), data[28 + n:]


def write_glb(doc: dict, blob: bytes) -> bytes:
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    blob += b"\0" * (-len(blob) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(js) + len(blob)) + struct.pack("<II", len(js), _JSON) + js
            + struct.pack("<II", len(blob), _BIN) + blob)


def _matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    m = np.eye(4)
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    m[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                 [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                 [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    m[:3, :3] = m[:3, :3] * np.array(node.get("scale", (1, 1, 1)), float)
    m[:3, 3] = node.get("translation", (0, 0, 0))
    return m


def bodies(doc: dict) -> list[dict]:
    """Every body of the GLB: mesh, matrix below the root (the root only turns mm and Z up into metres and Y up), names above it."""
    out, nodes = [], doc["nodes"]

    def walk(i: int, m: np.ndarray, path: list[str]):
        n = nodes[i]
        m = m @ _matrix(n)
        if "mesh" in n:
            out.append(dict(mesh=n["mesh"], matrix=m, name=n.get("name", ""), path=path))
        for c in n.get("children", ()):
            walk(c, m, path + [n.get("name", "")])

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        if "mesh" in nodes[root]:
            raise ViewError("the GLB has a body without a component")
        for c in nodes[root].get("children", ()):
            walk(c, np.eye(4), [])
    return out


def read_obj(data: bytes) -> list[dict]:
    """The bodies of an OBJ: corners and normals (one row per different pair) and the triangles."""
    out, v0, n0 = [], 1, 1
    for chunk in re.split(rb"(?m)^o ", data)[1:]:
        rows: dict[bytes, list[bytes]] = {b"v": [], b"vn": [], b"f": []}
        for line in chunk.split(b"\n")[1:]:
            k, _, rest = line.partition(b" ")
            if k in rows:
                rows[k].append(rest)
        v = np.array(b" ".join(rows[b"v"]).split(), float).reshape(-1, 3)
        vn = np.array(b" ".join(rows[b"vn"]).split(), float).reshape(-1, 3)
        f = np.array(b" ".join(rows[b"f"]).replace(b"//", b" ").split(), int)
        if not len(v) or f.size != 6 * len(rows[b"f"]):
            raise ViewError("the OBJ has a body without triangles and normals")
        pairs, idx = np.unique(f.reshape(-1, 2) - (v0, n0), axis=0, return_inverse=True)
        out.append(dict(name=chunk.split(b"\n", 1)[0].decode(errors="replace").strip(), pos=v[pairs[:, 0]], nrm=vn[pairs[:, 1]], idx=idx.reshape(-1), box=np.r_[v.min(0), v.max(0)]))
        v0, n0 = v0 + len(v), n0 + len(vn)
    return out


def volume(mesh: dict) -> float:
    a, b, c = (mesh["pos"][mesh["idx"][i::3]] for i in range(3))
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6


def light_view(glb: bytes, fine: bytes, coarse: bytes | None = None, *, missing_fine=(), missing_coarse=()) -> tuple[bytes, dict]:
    doc, blob = read_glb(glb)
    found = bodies(doc)
    lists = [read_obj(fine)] + ([read_obj(coarse)] if coarse is not None else [])
    missing = (set(missing_fine), set(missing_coarse))
    if coarse is None and missing[1]:
        raise ViewError("coarse OBJ omission was reported without a coarse OBJ")
    for objs, allowed in zip(lists, missing):
        for name in allowed:
            if sum(body["name"] == name for body in found) != 1:
                raise ViewError("the omitted OBJ body must name exactly one GLB body: %s" % name)
            if any(obj["name"] == name for obj in objs):
                raise ViewError("the OBJ contains the body reported as omitted: %s" % name)
        if len(objs) != len(found) - len(allowed):
            absent = sorted({body["name"] for body in found} - {obj["name"] for obj in objs})
            raise ViewError("the GLB has %d bodies, the OBJ %d; missing candidates: %s; reported omissions: %s" %
                            (len(found), len(objs), ", ".join(absent) or "unknown", ", ".join(sorted(allowed)) or "none"))

    def read(acc: int) -> np.ndarray:
        a = doc["accessors"][acc]
        view = doc["bufferViews"][a["bufferView"]]
        kind, wide = np.dtype(_KINDS[a["componentType"]]), 3 if a["type"] == "VEC3" else 1
        start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
        return np.ndarray((a["count"], wide), kind, blob, start, (view.get("byteStride") or wide * kind.itemsize, kind.itemsize))

    boxes = []
    for body in found:
        src = doc["meshes"][body["mesh"]]
        points = [read(p["attributes"]["POSITION"]) for p in src["primitives"]]
        if not points or not any(len(p) for p in points):
            raise ViewError("%s has no GLB vertices" % body["name"])
        pts = np.vstack(points)
        m = body["matrix"]
        boxes.append(np.r_[*(pts @ m[:3, :3].T + m[:3, 3]).min(0), *(pts @ m[:3, :3].T + m[:3, 3]).max(0)])
    matches = []
    for objs, allowed in zip(lists, missing):
        used = set()
        row = []
        for body, box in zip(found, boxes):
            if body["name"] in allowed:
                row.append(None)
                continue
            off = np.abs(np.asarray([o["box"] for o in objs]) - box).max(axis=1)
            order = np.argsort(off)
            j = next((int(i) for i in order if int(i) not in used), None)
            if j is None:
                raise ViewError("%s of the GLB has no unused OBJ body" % body["name"])
            used.add(j)
            if off[j] > SAME_BOX_MM:
                raise ViewError("%s of the GLB is not in the OBJ (%.3f mm)" % (body["name"], off[j]))
            row.append(objs[j])
        if len(used) != len(objs):
            raise ViewError("the OBJ has unmatched bodies")
        matches.append(row)

    # A GLB mesh may have several placed instances. A missing fine instance makes
    # the original GLB mesh the deterministic source for every such instance.
    fallback_meshes = {body["mesh"] for body, obj in zip(found, matches[0]) if obj is None}
    accessors, views, parts, meshes, materials, nodes = [], [], [], {}, doc.get("materials") or [], []
    size = drawn = 0

    def add(a: np.ndarray, kind: str, target: int, **extra) -> int:
        nonlocal size
        raw = a.tobytes()
        views.append(dict(buffer=0, byteOffset=size, byteLength=len(raw), target=target))
        accessors.append(dict(bufferView=len(views) - 1, componentType=5126 if a.dtype.kind == "f" else 5125, count=len(a), type=kind, **extra))
        parts.append(raw)
        size += len(raw)
        return len(accessors) - 1

    def surface(pos: np.ndarray, nrm: np.ndarray | None, idx: np.ndarray, material) -> dict:
        attributes = dict(POSITION=add(pos, "VEC3", 34962, min=pos.min(0).tolist(), max=pos.max(0).tolist()))
        if nrm is not None:
            attributes["NORMAL"] = add(nrm, "VEC3", 34962)
        prim = dict(attributes=attributes, indices=add(idx.reshape(-1).astype("<u4"), "SCALAR", 34963), mode=4)
        if material is not None:
            prim["material"] = material
        return prim

    def own_colours(prims: list[dict], name: str) -> tuple[list[dict], int]:
        """The surfaces of the GLB as they are, one per primitive, and their triangles."""
        made, tris = [], 0
        for p in prims:
            at = p["attributes"]
            pos = np.ascontiguousarray(read(at["POSITION"]))
            idx = read(p["indices"]) if "indices" in p else np.arange(len(pos))
            if (p.get("mode", 4) != 4 or len(pos) == 0 or not np.isfinite(pos).all()
                    or idx.size < 3 or idx.size % 3 or np.any(idx >= len(pos))):
                raise ViewError("%s has no valid GLB triangles" % name)
            made.append(surface(pos, np.ascontiguousarray(read(at["NORMAL"])) if "NORMAL" in at else None, idx, p.get("material")))
            tris += idx.size // 3
        return made, tris

    for body_index, body in enumerate(found):
        if body["mesh"] not in meshes and (body["mesh"] in fallback_meshes or
                len({p.get("material") for p in doc["meshes"][body["mesh"]]["primitives"]}) > 1):
            src = doc["meshes"][body["mesh"]]
            made, tris = own_colours(src["primitives"], body["name"])
            meshes[body["mesh"]] = (len(meshes), dict(name=src.get("name", ""), primitives=made), tris, False)
        if body["mesh"] not in meshes:
            src = doc["meshes"][body["mesh"]]
            prims = src["primitives"]
            m = body["matrix"]
            pts = np.vstack([read(p["attributes"]["POSITION"]) for p in prims]) @ m[:3, :3].T + m[:3, 3]
            box = np.r_[pts.min(0), pts.max(0)]
            pick, small = None, False
            for row in matches:
                pick0 = row[body_index]
                if pick0 is None:
                    continue
                j = pick0
                if pick is None:
                    pick = j
                    small = volume(pick) < SMALL_MM3
                elif small:
                    pick = j
            if pick is None:
                made, tris = own_colours(prims, body["name"])
                meshes[body["mesh"]] = (len(meshes), dict(name=src.get("name", ""), primitives=made), tris, False)
            else:
                r = np.linalg.inv(m)
                pos = (pick["pos"] @ r[:3, :3].T + r[:3, 3]).astype("<f4")
                nrm = pick["nrm"] @ r[:3, :3].T
                nrm = (nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)).astype("<f4")
                prim = surface(pos, nrm, pick["idx"], prims[0].get("material"))
                meshes[body["mesh"]] = (len(meshes), dict(name=src.get("name", ""), primitives=[prim]), len(pick["idx"]) // 3, small)
        k, _, tris, small = meshes[body["mesh"]]
        drawn += tris
        name = "Part_%d" % (len(nodes) + 1)
        extras = dict(family=name, explode=0, label=(body["path"] or [body["name"]])[-1], path=body["path"])
        if small:
            extras["ownEdges"] = True                       # the viewer finds outlines by angle; on a coarse round wire those are only facets
        nodes.append(dict(name=name, mesh=k, matrix=body["matrix"].T.reshape(-1).tolist(), extras=extras))
    nodes.append(dict(name="Model", children=list(range(len(nodes)))))
    out = dict(asset=dict(version="2.0", generator="motor_ai_sim.cad.solidcraft_view", extras=dict(units="mm")), scene=0,
               scenes=[dict(nodes=[len(nodes) - 1])], nodes=nodes, meshes=[m[1] for m in meshes.values()], accessors=accessors,
               bufferViews=views, buffers=[dict(byteLength=size)])
    if materials:
        out["materials"] = materials
    info = dict(bodies=len(found), meshes=len(meshes), triangles=drawn)
    if fallback_meshes:
        info["glb_fallback_bodies"] = [body["name"] for body in found if body["mesh"] in fallback_meshes]
    return write_glb(out, b"".join(parts)), info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("glb", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--fine", type=Path, required=True)
    ap.add_argument("--coarse", type=Path)
    a = ap.parse_args(argv)
    try:
        data, info = light_view(a.glb.read_bytes(), a.fine.read_bytes(), a.coarse.read_bytes() if a.coarse else None)
    except ViewError as e:
        print("refused: %s" % e, file=sys.stderr)
        return 1
    a.out.write_bytes(data)
    print(json.dumps(dict(info, bytes=len(data))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
