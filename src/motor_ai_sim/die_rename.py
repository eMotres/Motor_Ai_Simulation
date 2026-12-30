"""Safe RENAME of a die: every store keyed by the die name moves with it.

``PATCH /api/family/die/{die}`` used to move the folder and the configurations'
back-reference and nothing else, so a rename orphaned everything that is keyed by
the NAME: the stored duty results and their history, the motor grants of the
accounts, the per-die access list, the development projects that link the motor,
the production records, the CAD models, the catalog cards ...  (owner decision
2026-10-26: names are now editable, so a rename must never lose data.)

This module is the one place that knows the list.  A rename is a TRANSACTION:

* every step is a small function ``step(ctx) -> [change, ...]``.  With
  ``ctx.dry_run`` it only reports what it would change (``?dry_run=1``); applied, it
  mutates AND registers an undo closure;
* the steps run in a fixed order; when one raises, the undo closures of the steps
  that already ran are called in reverse order and the error is re-raised, so a
  half-renamed die is never left behind;
* a finished rename writes one admin-audit entry (``die.rename``) and a log line.

SCOPE.  Stores of the caller's own workspace (results, panel memory, active
context, "My motors", last motor, saved simulations) follow every rename.  When the
die that is renamed IS the shared catalog's die, the same stores of EVERY workspace
follow (customers and agents solve the shared motors in their own ledgers) - except in
a workspace that holds its own die of that name, where the name means that copy.
Stores of the SHARED catalog (account grants, the die access list, projects,
production, CAD) follow only in that case too - a user renaming a private copy in his
workspace must not retarget what the shared catalog's name means to everybody else.
Deploy-managed files that are read-only for the application (the repository's
``cooling_options.yaml``, the passport / propeller-S1 folders) cannot be rewritten
here; when they name the old die the response lists them under ``manual`` with the
exact path, so the operator can move them.

Every change descriptor is ``{"store": <short name>, "where": <path or key>,
"change": <what>}``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger(__name__)


class RenameBlocked(Exception):
    """The rename must not start (HTTP 409 in the route): the message says why."""


@dataclass
class Ctx:
    fam: Any                       # routes.family (paths, yaml helpers, context file)
    old: str
    new: str
    src_dir: Path
    dst_dir: Path
    dry_run: bool
    glob_scope: bool               # does the shared catalog's name change too?
    actor: str = ""
    undo: List[Callable[[], None]] = field(default_factory=list)
    after: List[Callable[[], None]] = field(default_factory=list)    # append-only audit lines: only once all steps passed
    changes: List[Dict[str, Any]] = field(default_factory=list)
    manual: List[Dict[str, Any]] = field(default_factory=list)
    configs: List[str] = field(default_factory=list)
    ws_roots: Optional[List[Path]] = None                            # see ``roots``
    was: Dict[str, str] = field(default_factory=dict)                # sha256 of the die's documents before the rename

    @property
    def roots(self) -> List[Path]:
        """The workspaces whose own stores may name the die: the caller's, and for a shared die every one that has no own
        die of the old or the new name (``config_move.workspace_roots``)."""
        if self.ws_roots is None:
            from motor_ai_sim.config_move import workspace_roots
            self.ws_roots = workspace_roots(self.fam, self.glob_scope, (self.old, self.new), self.src_dir.parent)
        return self.ws_roots

    @property
    def cur(self) -> Path:
        """Where the die's folder is NOW: the source while only planning, the target after the move."""
        return self.src_dir if self.dry_run else self.dst_dir

    def add(self, store: str, where: Any, change: str, **extra: Any) -> None:
        self.changes.append({"store": store, "where": str(where), "change": change, **extra})


# ── tiny helpers ─────────────────────────────────────────────────────────────

def walk_replace(obj: Any, old: str, new: str, keys: tuple = ("die",)) -> int:
    """Replace, in place, every ``{key: old}`` (key in ``keys``) found anywhere in ``obj``.
    Returns how many values changed."""
    n = 0
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if k in keys and isinstance(v, str) and v == old:
                obj[k] = new
                n += 1
            elif isinstance(v, (dict, list)):
                n += walk_replace(v, old, new, keys)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                n += walk_replace(v, old, new, keys)
    return n


def _read_bytes(p: Path) -> Optional[bytes]:
    try:
        return p.read_bytes()
    except OSError:
        return None


def _restore_bytes(p: Path, data: Optional[bytes]) -> None:
    """The undo of a write: ``p`` holds ``data`` again (``None``: it did not exist).  A temporary file with the mode of ``p``
    replaces it, so somebody reading meanwhile gets a whole document; in place only where it cannot be replaced (a file held
    open on Windows): an undo must not be lost."""
    if data is None:
        try:
            p.unlink()
        except OSError:
            pass
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex}.tmp")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        there = p.exists()
        with os.fdopen(os.open(tmp, flags, 0o600 if there else 0o666), "wb") as fh:
            fh.write(data)
        if there:
            shutil.copymode(p, tmp)
        os.replace(tmp, p)
    except OSError:
        p.write_bytes(data)
    finally:
        tmp.unlink(missing_ok=True)


def _json_file_rename(ctx: Ctx, store: str, path: Path, mutate: Callable[[Any], int],
                      what: str, indent: Optional[int] = 2) -> bool:
    """Read ``path`` (JSON), let ``mutate`` rewrite the document in place (returns how many
    places it changed), write it back atomically, register the undo.  A missing / corrupt /
    unchanged file is skipped.  Returns True when something changed (or would).

    The whole of it under the store's own lock (``json_store.lock_for``, the one every other writer of these files
    takes): the rename runs while people work, and a save landing between this read and this write was overwritten."""
    if not path.is_file():
        return False
    from motor_ai_sim import json_store
    with (_null_cm() if ctx.dry_run else json_store.lock_for(path)):
        raw = _read_bytes(path)
        try:
            doc = json.loads((raw or b"").decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return False
        n = mutate(doc)
        if not n:
            return False
        ctx.add(store, path, f"{what} ({n})")
        if ctx.dry_run:
            return True
        json_store.atomic_write_json(path, doc, indent=indent)
        ctx.undo.append(lambda p=path, b=raw: _restore_bytes(p, b))
    return True


def _field3d_tree(doc: Any) -> bool:
    """The shared point store has three name levels and object entries."""
    return isinstance(doc, dict) and all(
        isinstance(configs, dict) and all(
            isinstance(duties, dict) and all(isinstance(entry, dict) for entry in duties.values())
            for duties in configs.values())
        for configs in doc.values())


#: the lists of ``project.json`` whose rows name a motor as ``{"die", "config"}``: one list for the die rename and for the move of
#: a configuration (``config_move.py``) - a new list of that shape is added HERE.
PROJECT_MOTOR_ROWS = ("linked_motors", "linked_productions", "motor_history", "grant_removal_candidates", "order_requests")


def follow_project_files(ctx: Any, rewrite: Callable[..., bool], names: Callable[[dict], bool],
                         retarget: Callable[[dict], Any], details: Dict[str, Any]) -> None:
    """The documents of a project that point at ONE motor: the live cost estimate (``settings.target_motor``, the motor it
    prices) and the timeline (``production``, the motor whose production drives the forecast).  ``names`` tells whether such a
    reference is the renamed motor, ``retarget`` rewrites it.  Both documents count their edits in ``revision``: it goes up with
    the rewrite, so an editor holding the old one gets the usual conflict instead of saving the old name back.  The frozen
    snapshots of an estimate are not rewritten.  Shared by the die rename and by ``config_move.py``."""
    from motor_ai_sim import json_store
    from motor_ai_sim.development import cost_estimate_store as CS
    from motor_ai_sim.development import store as PS
    from motor_ai_sim.development import timeline_routes as TR

    def _target(doc: dict) -> Any:
        settings = doc.get("settings")
        return settings.get("target_motor") if isinstance(settings, dict) else None
    files = (("cost_estimate", CS.ESTIMATE, "target motor", _target, CS.audit, "target_motor.follow"),
             ("project_timeline", TR.TIMELINE, "production of the forecast", lambda doc: doc.get("production"),
              TR.audit, "production.follow"))
    try:
        projects = PS.list_projects()
    except Exception:                                       # noqa: BLE001 - no project store: nothing to do
        return
    for project in projects:
        pid = str(project.get("id") or "")
        if not PS.valid_id(pid):
            continue
        for store, name, what, reference, audit, action in files:
            def _m(doc: Any, reference=reference) -> int:
                ref = reference(doc) if isinstance(doc, dict) else None
                if not (isinstance(ref, dict) and names(ref)):
                    return 0
                retarget(ref)
                try:
                    doc["revision"] = int(doc.get("revision") or 0) + 1
                except (TypeError, ValueError):
                    pass
                return 1
            try:
                path = PS._file(pid, name)
            except ValueError:
                continue
            if not path.is_file():
                continue
            with (_null_cm() if ctx.dry_run else json_store.lock_for(path)):
                if rewrite(ctx, store, path, _m, what) and not ctx.dry_run:
                    ctx.after.append(lambda pid=pid, audit=audit, action=action: audit(
                        pid, ctx.actor or "system", action, details))


def follow_saved_choices(ctx: Any, rewrite: Callable[..., bool], root: Path, names: Callable[[dict], bool],
                         retarget: Callable[[dict], Any]) -> None:
    """What a workspace has saved about a motor it names as ``{"die", "config"}``: the last motor of each account
    (``.user_prefs.json``, Configure opens it again), the configuration a saved simulation was made from
    (``saved_simulations.json`` ``source``: the snapshots of an archived configuration are hidden by it), the motor a saved
    design starts from (``agent_designs/*/design.json`` ``base``: it is computed from that motor's files) with its
    alternatives, and the motor of a node of a saved system graph (``system_graphs/*.json``).  ``names`` and ``retarget``
    as in :func:`follow_project_files`."""
    def _rows(rows: Any) -> int:
        hit = [r for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict) and names(r)]
        for ref in hit:
            retarget(ref)
        return len(hit)

    def _last(doc: Any) -> int:
        n = 0
        for entry in (doc.values() if isinstance(doc, dict) else []):
            sel = entry.get("last_motor") if isinstance(entry, dict) else None
            if isinstance(sel, dict) and names(sel):
                retarget(sel)
                n += 1
        return n

    def _sims(doc: Any) -> int:
        n = 0
        for items in (doc.values() if isinstance(doc, dict) else []):
            for e in (items if isinstance(items, list) else []):
                src = e.get("source") if isinstance(e, dict) else None
                if isinstance(src, dict) and names(src):
                    retarget(src)
                    n += 1
        return n
    rewrite(ctx, "last_motor", root / ".user_prefs.json", _last, "last motor of an account")
    rewrite(ctx, "saved_simulations", root / "saved_simulations.json", _sims, "source of a saved simulation")

    def _design(doc: Any) -> int:
        return _rows([doc.get("base")]) + _rows(doc.get("alternatives")) if isinstance(doc, dict) else 0

    def _graph(doc: Any) -> int:
        nodes = doc.get("nodes") if isinstance(doc, dict) else None
        return _rows([node.get("parameters") for node in (nodes if isinstance(nodes, list) else []) if isinstance(node, dict)])
    for p in sorted((root / "agent_designs").glob("*/design.json")):
        rewrite(ctx, "agent_designs", p, _design, "motor of a saved design")
    for p in sorted((root / "system_graphs").glob("*.json")):
        rewrite(ctx, "system_graphs", p, _graph, "motor of a system graph")


def follow_digest(ctx: Any, rewrite: Callable[..., bool], names: Callable[[dict], bool], retarget: Callable[[dict], Any]) -> None:
    """The activity digest of a production (``digest/store.py``) is filed under ``production:<die>/<config>``: its settings (mode,
    frequency, who receives it, who left it) and its state (the end of the last period, the draft that waits).  Left under the old
    name they are lost, and a group without settings runs on the default ``auto``: mails that were switched off, or that waited for
    an approval, went out to every member by themselves.  A draft that can still be sent follows with its scope; its text is not
    touched, the next run renews it.  ``names`` and ``retarget`` as in :func:`follow_project_files`."""
    from motor_ai_sim.digest import store as DG

    def _scope(scope: Any) -> str:
        hit = DG.parse_scope(scope)
        ref = {"die": hit[1][0], "config": hit[1][1]} if hit and hit[0] == "production" else None
        if ref is None or not names(ref):
            return ""
        retarget(ref)
        return DG.production_scope(ref["die"], ref["config"])

    def _keys(doc: Any) -> int:
        n = 0
        for key in list(doc) if isinstance(doc, dict) else []:
            new = _scope(key)
            if new and new != key:
                doc[new] = doc.pop(key)              # a record left under the new name belongs to no production: replaced
                n += 1
        return n

    def _draft(doc: Any) -> int:
        new = _scope(doc.get("scope")) if isinstance(doc, dict) and doc.get("status") in DG.OPEN_STATUSES else ""
        if new:
            doc["scope"] = new
        return int(bool(new))
    rewrite(ctx, "digest_settings", DG._settings_file(), _keys, "who gets the activity digest of the production, and how")
    rewrite(ctx, "digest_state", DG._state_file(), _keys, "period and waiting draft of the activity digest")
    for p in sorted((DG.root() / "drafts").glob("d-*.json")):
        rewrite(ctx, "digest_draft", p, _draft, "an activity digest that waits")


def follow_shop_allocations(ctx: Any, rewrite: Callable[..., bool], own: Path, names: Callable[[dict], bool],
                            retarget: Callable[[dict], Any]) -> None:
    """A shop order names the productions its lines were bought for (``orders[].lines[].allocations[]``, production/shop_orders.py),
    and the cost of a production adds up the purchases of EVERY production that name it.  The production's own folder (``own``)
    is rewritten as it moves; these are the orders of the others."""
    from motor_ai_sim.production import shop_orders as SO

    def _orders(doc: Any) -> int:
        n = 0
        for order in (doc.get("orders") or []) if isinstance(doc, dict) else []:
            for line in (order.get("lines") or []) if isinstance(order, dict) else []:
                for a in (line.get("allocations") or []) if isinstance(line, dict) else []:
                    if isinstance(a, dict) and names(a):
                        retarget(a)
                        n += 1
        return n
    for p in SO._shop_files():
        if own not in p.parents:
            rewrite(ctx, "shop_allocations", p, _orders, "bought in another production for this one")


def rewrite_records(ctx: Any, folder: Path, rels: Any, change: Callable[[Any], int]) -> None:
    """The JSON records of a folder that has just moved still name its old owner: rewrite each one AS IT IS NOW, under its lock
    (a message somebody posted since the plan was read stays), and register the undo."""
    from motor_ai_sim import json_store
    for rel in rels:
        p = folder / rel
        with json_store.lock_for(p):
            raw = _read_bytes(p)
            try:
                doc = json.loads((raw or b"").decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if change(doc):
                json_store.atomic_write_json(p, doc)
                ctx.undo.append(lambda p=p, b=raw: _restore_bytes(p, b))


def _rename_key(d: Any, old: str, new: str) -> bool:
    if isinstance(d, dict) and old in d:
        if new in d:
            raise RenameBlocked(f"'{new}' already has entries in this store")
        d[new] = d.pop(old)
        return True
    return False


# ── step 1: the folder, die.yaml, configurations ────────────────────────────

def step_folder(ctx: Ctx) -> None:
    fam = ctx.fam
    src, dst = ctx.src_dir, ctx.dst_dir
    ctx.add("catalog", src, f"folder moves to '{dst.name}'")
    ctx.configs = sorted(p.stem for p in src.glob("*.yaml") if p.name != "die.yaml")
    ctx.add("catalog", src / "die.yaml", f"name -> '{ctx.new}'")
    for c in ctx.configs:
        ctx.add("catalog", src / f"{c}.yaml", f"die back-reference -> '{ctx.new}'")
    hist_src = src.parent / ".history" / ctx.old          # the catalog history sits beside the dies
    hist_dst = src.parent / ".history" / ctx.new
    if hist_src.is_dir():
        if hist_dst.exists():
            raise RenameBlocked(f"catalog history folder '.history/{ctx.new}' already exists")
        ctx.add("catalog_history", hist_src, "history folder moves with the die")
    originals = {p.name: p.read_bytes() for p in src.glob("*.yaml")}
    ctx.was = {n: hashlib.sha256(b).hexdigest() for n, b in originals.items()}
    if ctx.dry_run:
        return
    src.rename(dst)
    ctx.undo.append(lambda: (dst.rename(src),
                             [_restore_bytes(src / n, b) for n, b in originals.items()]))
    had_history = hist_src.is_dir()
    kept = {f.name for f in hist_src.iterdir()} if had_history else set()
    if had_history:
        hist_src.rename(hist_dst)

    def _undo_history() -> None:
        # the saves below file snapshots of the pre-rename versions under the new name;
        # a rollback removes what the rename itself added
        if hist_dst.is_dir():
            for f in hist_dst.iterdir():
                if f.name not in kept:
                    f.unlink()
            if had_history:
                hist_dst.rename(hist_src)
            elif not any(hist_dst.iterdir()):
                hist_dst.rmdir()
    ctx.undo.append(_undo_history)
    d = fam._load_yaml(dst / "die.yaml", "die")
    d["name"] = ctx.new
    walk_replace(d, ctx.old, ctx.new)
    fam._save_yaml(dst / "die.yaml", d)
    for c in ctx.configs:
        doc = fam._load_yaml(dst / f"{c}.yaml", "configuration")
        doc["die"] = ctx.new
        walk_replace(doc, ctx.old, ctx.new)
        fam._save_yaml(dst / f"{c}.yaml", doc)


# ── step 2: other dies that were derived from this one ──────────────────────

def step_derived_from(ctx: Ctx) -> None:
    fam = ctx.fam
    for p in sorted(ctx.src_dir.parent.glob("*/die.yaml")):
        if p.parent.name in (ctx.old, ctx.new):
            continue
        try:
            doc = fam._load_yaml(p, "die")
        except Exception:                                   # noqa: BLE001 - a broken sibling is not ours
            continue
        derived = doc.get("derived_from")
        if not (isinstance(derived, dict) and derived.get("die") == ctx.old):
            continue
        ctx.add("catalog", p, f"derived_from.die -> '{ctx.new}'")
        if ctx.dry_run:
            continue
        raw = p.read_bytes()
        hist = p.parent.parent / ".history" / p.parent.name
        kept = {f.name for f in hist.iterdir()} if hist.is_dir() else set()
        derived["die"] = ctx.new
        fam._save_yaml(p, doc)

        def _undo(p=p, b=raw, hist=hist, kept=kept) -> None:
            _restore_bytes(p, b)
            if hist.is_dir():                       # the snapshot that save filed
                for f in hist.iterdir():
                    if f.name not in kept:
                        f.unlink()
        ctx.undo.append(_undo)


# ── step 3: stored field files (npz meta carries the die name) ──────────────

def step_fields(ctx: Ctx) -> None:
    from motor_ai_sim import duty_fields as DF
    root = ctx.cur / "runs"
    if not root.is_dir():
        return
    files = [p for p in sorted(root.rglob("*.npz")) if p.parent.name == "fields"]
    todo = [p for p in files if DF.meta_die(p) == ctx.old]
    for p in todo:
        ctx.add("duty_fields", p, f"meta die -> '{ctx.new}'")
    if ctx.dry_run:
        return
    for p in todo:
        if DF.retag_meta(p, die=ctx.new):
            ctx.undo.append(lambda p=p: DF.retag_meta(p, die=ctx.old))


# ── step 4: duty results (+ per-kind history) ────────────────────────────────

def step_field3d_points(ctx: Ctx) -> None:
    """Strictly re-key the shared 3-D point store without changing its entries."""
    if not ctx.glob_scope:
        return
    from motor_ai_sim.workspace import shared_root
    from motor_ai_sim import json_store
    path = shared_root() / "field3d_points.json"
    if not path.is_file():
        return
    with json_store.lock_for(path):
        raw = _read_bytes(path)
        try:
            doc = json.loads((raw or b"").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise RenameBlocked("field3d_points.json is unreadable") from exc
        if not _field3d_tree(doc):
            raise RenameBlocked("field3d_points.json is broken")
        if ctx.old not in doc:
            return
        if ctx.new in doc:
            raise RenameBlocked(f"'{ctx.new}' already has entries in field3d_points.json")
        ctx.add("field3d_points", path, f"motor key -> '{ctx.new}'")
        if ctx.dry_run:
            return
        doc[ctx.new] = doc.pop(ctx.old)
        json_store.atomic_write_json(path, doc, indent=1)
        ctx.undo.append(lambda p=path, b=raw: _restore_bytes(p, b))


def step_duty_results(ctx: Ctx) -> None:
    from motor_ai_sim import duty_results as DR
    # the legacy per-die ledger travels in the folder; its keys name the die too
    legacy = ctx.cur / ".duty_results.json"
    if legacy.is_file():
        def _m(doc):
            n = 0
            for block in ("results", "history"):
                n += int(_rename_key(doc.get(block), ctx.old, ctx.new))
            return n
        _json_file_rename(ctx, "duty_results", legacy, _m, "results/history key renamed", indent=None)
    # THE SHARED CATALOG'S LEDGER is chosen by what is renamed, not by the request identity: a call without the
    # verified-admin context (a worker that lost the headers, an in-process call) must not silently miss it.  Then every
    # workspace: a customer or an agent account that solved the shared motor filed the answers in its own ledger.
    from motor_ai_sim import workspace as W
    stores: List[Optional[Path]] = [None]                    # None = the usual choice of this request
    if ctx.glob_scope and W.layering():
        stores = [DR.shared_store_path()] + [r / ".duty_results.json" for r in ctx.roots]
    seen = {legacy.resolve()}
    for i, forced in enumerate(stores):
        with DR.using_store(forced):
            try:
                store = DR.store_path()
            except Exception:                               # noqa: BLE001
                continue
            if store.resolve() in seen:
                continue
            seen.add(store.resolve())
            rows = DR.die_rows(ctx.old)
            found = bool(rows["results"] or rows["history"])
            # the first one is always reported - a missing or empty store is visible in the dry run, not silently skipped
            if found or i == 0:
                ctx.add("duty_results", store,
                        "results + per-kind history re-keyed" if found else
                        ("no rows for this die in this store" if rows["exists"] else "store file does not exist"),
                        exists=rows["exists"], rows={"results": rows["results"], "history": rows["history"]})
            if ctx.dry_run or not found:
                continue
            try:
                moved = DR.rename_die(ctx.old, ctx.new)
            except ValueError as exc:
                raise RenameBlocked(f"{store}: {exc}") from exc
            if moved:
                def _undo(forced=forced) -> None:
                    with DR.using_store(forced):
                        DR.rename_die(ctx.new, ctx.old)
                ctx.undo.append(_undo)


# ── step 5: the active family context ────────────────────────────────────────

def step_context(ctx: Ctx) -> None:
    from motor_ai_sim.config_move import _unique_paths
    def _m(doc):
        n = 0
        if isinstance(doc, dict):
            for k in ("die", "released_from"):
                if doc.get(k) == ctx.old:
                    doc[k] = ctx.new
                    n += 1
            tf = doc.get("transitioned_from")
            if isinstance(tf, dict) and tf.get("die") == ctx.old:
                tf["die"] = ctx.new
                n += 1
        return n
    for p in _unique_paths([ctx.fam._ctx_file()] + [r / ".family_context.json" for r in ctx.roots]):
        _json_file_rename(ctx, "active_context", p, _m, "active die")


# ── step 6: the memories of the workspaces (``Ctx.roots``) ───────────────────

def step_workspace_memory(ctx: Ctx) -> None:
    # remembered Thermal fields per motor: "<die>|<config>" keys
    def _panel(doc):
        n = 0
        thermal = doc.get("thermal") if isinstance(doc, dict) else None
        for entry in (thermal.values() if isinstance(thermal, dict) else []):
            if not isinstance(entry, dict):
                continue
            by = entry.get("by_motor")
            if isinstance(by, dict):
                for key in list(by):
                    die, sep, cfg = str(key).partition("|")
                    if sep and die == ctx.old:
                        by[f"{ctx.new}|{cfg}"] = by.pop(key)
                        n += 1
            mk = entry.get("motor")
            if isinstance(mk, str) and "|" in mk and mk.partition("|")[0] == ctx.old:
                entry["motor"] = f"{ctx.new}|{mk.partition('|')[2]}"
                n += 1
        return n
    # "My motors": the provenance link of a private copy
    def _mine(doc):
        n = 0
        for entries in (doc.values() if isinstance(doc, dict) else []):
            for e in (entries.values() if isinstance(entries, dict) else []):
                src = e.get("src") if isinstance(e, dict) else None
                if isinstance(src, dict) and src.get("die") == ctx.old:
                    src["die"] = ctx.new
                    n += 1
        return n
    for base in ctx.roots:
        _json_file_rename(ctx, "panel_settings", base / ".panel_settings.json", _panel,
                          "per-motor Thermal memory re-keyed")
        _json_file_rename(ctx, "my_motors", base / "user_motors.json", _mine,
                          "source die of a private copy")
        follow_saved_choices(ctx, _json_file_rename, base, lambda ref: ref.get("die") == ctx.old,
                             lambda ref: ref.__setitem__("die", ctx.new))


# ── step 7: catalog cards + presets named after the die ──────────────────────

def _card_name(name: str, old: str, new: str, configs: List[str]) -> Optional[str]:
    low = name.casefold()
    if low == old.casefold():
        return new
    for c in configs:
        if low == f"{old} {c}".casefold():
            return f"{new} {c}"
    return None


def follow_cards(ctx: Any, rewrite: Callable[..., bool], roots: List[Path], fix: Callable[[dict], int]) -> None:
    """The motor cards (``motor_catalog.json``) and presets (``motor_presets.json``): the caller's own, those of the workspaces
    ``roots`` and, for a motor of the shared catalogue (``ctx.glob_scope``), the reference cards and templates every account
    reads (``<shared>/...``).  A card is tied to its motor by the name (``"<die> <config>"``) and nothing else, so it follows
    wherever it is stored.  ``fix`` rewrites one card and returns how many of its values changed; ``rewrite`` is the JSON writer
    of the calling module.  Shared by the die rename and by ``config_move.py``."""
    from motor_ai_sim import workspace as W
    from motor_ai_sim.config_move import _unique_paths
    from motor_ai_sim.routes import catalog as CAT
    from motor_ai_sim.routes import presets as PRE
    bases = list(roots) + ([Path(str(W.shared_root()))] if ctx.glob_scope and W.layering() else [])

    def _all(cards: Any) -> int:
        return sum(fix(m) for m in cards if isinstance(m, dict))
    for p in _unique_paths([CAT._catalog_path()] + [b / "motor_catalog.json" for b in bases]):
        rewrite(ctx, "catalog_cards", p, lambda doc: _all((doc.get("motors") if isinstance(doc, dict) else None) or []), "card name")
    for p in _unique_paths([PRE._presets_path()] + [b / "motor_presets.json" for b in bases]):
        rewrite(ctx, "presets", p, lambda doc: _all(doc.values() if isinstance(doc, dict) else []), "preset name")


def step_catalog_cards(ctx: Ctx) -> None:
    def _fix(m: dict) -> int:
        n = 0
        if m.get("die") == ctx.old:
            m["die"] = ctx.new
            n += 1
        name = _card_name(m["name"], ctx.old, ctx.new, ctx.configs) if isinstance(m.get("name"), str) else None
        if name:
            m["name"] = name
            n += 1
        return n
    follow_cards(ctx, _json_file_rename, ctx.roots, _fix)


# ── shared-catalog steps (glob_scope only) ───────────────────────────────────

def step_grants(ctx: Ctx) -> None:
    from motor_ai_sim import users
    hits, undo = users.rename_die_in_grants(ctx.old, ctx.new, dry_run=ctx.dry_run)
    for email, what in hits:
        ctx.add("user_grants", email, what)
    if undo is not None:
        ctx.undo.append(undo)


def step_die_access(ctx: Ctx) -> None:
    from motor_ai_sim import motor_access
    hit, undo = motor_access.rename_die_access(ctx.old, ctx.new, dry_run=ctx.dry_run)
    if hit:
        ctx.add("die_access", motor_access.die_access_file(), "visibility / client list re-keyed")
    if undo is not None:
        ctx.undo.append(undo)


def step_projects(ctx: Ctx) -> None:
    from motor_ai_sim import users
    from motor_ai_sim.development import store as PS
    low = ctx.old.casefold()

    def _key(die: str, cfg: str) -> str:
        return f"{die.casefold()}\0{cfg.casefold()}"

    def _rewrite(project: dict) -> int:
        n = 0
        for block in PROJECT_MOTOR_ROWS:
            for row in project.get(block) or []:
                if isinstance(row, dict) and str(row.get("die") or "").casefold() == low:
                    row["die"] = ctx.new
                    n += 1
        ledger = project.get("project_motor_grants")
        if isinstance(ledger, dict):
            for key in list(ledger):
                entry = ledger[key]
                die, sep, cfg = str(key).partition("\0")
                if sep and die.casefold() == low:
                    ledger[_key(ctx.new, cfg)] = ledger.pop(key)
                    n += 1
                    entry = ledger[_key(ctx.new, cfg)]
                if isinstance(entry, dict):
                    gk = str(entry.get("grant_key") or "")
                    gdie, gsep, gcfg = gk.rpartition("/")
                    if gsep and gdie == ctx.old:
                        entry["grant_key"] = f"{ctx.new}/{gcfg}"
                        n += 1
        return n

    def _rewrite_snapshot(snap: Any) -> int:
        n = 0
        machine = snap.get("machine") if isinstance(snap, dict) else None
        if isinstance(machine, dict) and str(machine.get("die_name") or "").casefold() == low:
            machine["die_name"] = ctx.new
            n += 1
        scope = snap.get("access_scope") if isinstance(snap, dict) else None
        if (isinstance(scope, dict) and scope.get("kind") == "catalog"
                and str(scope.get("die") or "").casefold() == low):
            scope["die"] = ctx.new
            scope["grant_key"] = f"{ctx.new}/{scope.get('config') or ''}"
            n += 1
        return n

    try:
        projects = PS.list_projects()
        index_exists = PS.index_path().is_file()
    except Exception:                                       # noqa: BLE001 - no store: nothing to do
        return
    if not projects and not index_exists:
        return
    index_path = PS.index_path()

    def _edit(doc: dict) -> None:
        _rewrite(doc)

    with (_null_cm() if ctx.dry_run else PS.project_transaction()), users._LOCK:
        for project in projects:
            pid = str(project.get("id") or "")
            if not PS.valid_id(pid):
                continue
            # the immutable motor snapshots keep their content; only the NAME that
            # opens them (machine.die_name, access_scope) follows the rename, or the
            # grant check of a snapshot would look for the old name
            snaps = []
            snap_dir = PS.path_for(pid) / "snapshots"
            for sp in (sorted(snap_dir.glob("*.json")) if snap_dir.is_dir() else []):
                raw = _read_bytes(sp)
                try:
                    doc = json.loads((raw or b"{}").decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                k = _rewrite_snapshot(doc)
                if k:
                    snaps.append((sp, raw, doc))
                    ctx.add("project_snapshots", sp, f"machine name / access scope ({k})")
            n = _rewrite(copy.deepcopy(project))
            if n:
                ctx.add("projects", f"{pid}/project.json",
                        f"linked motor / history / grant ledger rows ({n})")
            if ctx.dry_run or not (n or snaps):
                continue
            from motor_ai_sim import json_store
            for sp, raw, doc in snaps:
                json_store.atomic_write_json(sp, doc)
                ctx.undo.append(lambda sp=sp, raw=raw: _restore_bytes(sp, raw))
            if n:
                before = copy.deepcopy(project)
                PS.mutate_project(pid, _edit)
                ctx.undo.append(lambda pid=pid, before=before: PS.save_json(pid, "project.json", before))
                ctx.after.append(lambda pid=pid: PS.append_audit(
                    pid, ctx.actor or "system", "motor.rename", "motor", ctx.old, {"to": ctx.new}))
        # the motor -> project index (key = casefolded die + config)
        idx_raw = _read_bytes(index_path)
        idx = PS.load_index()
        motors = idx.get("motors") if isinstance(idx, dict) else None
        moved = 0
        if isinstance(motors, dict):
            for key in list(motors):
                row = motors[key]
                die, sep, cfg = str(key).partition("\0")
                if sep and (die == low or (isinstance(row, dict)
                                            and str(row.get("die") or "").casefold() == low)):
                    if isinstance(row, dict):
                        row["die"] = ctx.new
                    motors[_key(ctx.new, cfg)] = motors.pop(key)
                    moved += 1
        if moved:
            ctx.add("project_index", index_path, f"motor index rows re-keyed ({moved})")
            if not ctx.dry_run:
                PS.save_index(idx)
                ctx.undo.append(lambda: _restore_bytes(index_path, idx_raw))


def step_project_files(ctx: Ctx) -> None:
    """The live cost estimate and the timeline of every project that names a motor of this die."""
    follow_project_files(ctx, _json_file_rename,
                         lambda ref: str(ref.get("die") or "").casefold() == ctx.old.casefold(),
                         lambda ref: ref.__setitem__("die", ctx.new),
                         {"from": ctx.old, "to": ctx.new, "why": "die.rename"})


def step_shop_allocations(ctx: Ctx) -> None:
    """The purchases of other productions that were allocated to a production of this die."""
    from motor_ai_sim.production import store as PR
    try:
        own = PR.production_root() / PR._safe_slug(ctx.old if ctx.dry_run else ctx.new)
    except Exception:                                       # noqa: BLE001
        return
    follow_shop_allocations(ctx, _json_file_rename, own, lambda ref: str(ref.get("die") or "").casefold() == ctx.old.casefold(),
                            lambda ref: ref.__setitem__("die", ctx.new))


def step_digest(ctx: Ctx) -> None:
    """The activity digests of the productions of this die."""
    follow_digest(ctx, _json_file_rename, lambda ref: ref["die"].casefold() == ctx.old.casefold(),
                  lambda ref: ref.__setitem__("die", ctx.new))


class _null_cm:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def step_production(ctx: Ctx) -> None:
    from motor_ai_sim.production import store as PR
    try:
        root = PR.production_root()
    except Exception:                                       # noqa: BLE001
        return
    old_dir, new_dir = root / PR._safe_slug(ctx.old), root / PR._safe_slug(ctx.new)
    if not old_dir.is_dir():
        return
    moving = old_dir != new_dir
    if moving and new_dir.exists() and any(new_dir.iterdir()):
        raise RenameBlocked(f"production folder '{new_dir.name}' already exists")
    cur = old_dir
    jsons = [p for p in sorted(cur.rglob("*.json")) if "files" not in p.relative_to(cur).parts]
    originals = {p.relative_to(cur): _read_bytes(p) for p in jsons}
    productions = sorted(p.name for p in cur.iterdir() if p.is_dir())
    ctx.add("production", old_dir, (f"folder moves to '{new_dir.name}'" if moving else "records keep their folder")
            + f"; {len(productions)} production(s)")
    for rel, raw in originals.items():
        try:
            doc = json.loads((raw or b"{}").decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if walk_replace(doc, ctx.old, ctx.new):
            ctx.add("production", old_dir / rel, "die field")
    if ctx.dry_run:
        return
    if moving:
        if new_dir.exists():
            new_dir.rmdir()
        old_dir.rename(new_dir)
        ctx.undo.append(lambda: new_dir.rename(old_dir))
    rewrite_records(ctx, new_dir, originals, lambda doc: walk_replace(doc, ctx.old, ctx.new))
    for cfg_slug in productions:
        ctx.after.append(lambda c=cfg_slug: PR.append_audit(ctx.new, c, {
            "action": "die.rename", "from": ctx.old, "to": ctx.new,
            "actor": ctx.actor or "system",
            "time": __import__("datetime").datetime.now().isoformat(timespec="seconds")}))


def step_motor_revisions(ctx: Ctx) -> None:
    """The product revision records (``<shared>/motor_revisions/revisions.json``, Rev A / Rev B ...) name their die.  A lineage
    title that is still the automatic ``"<die> · <cfg>"`` follows, and a snapshot that matched the live documents is taken again
    from the renamed ones (only the names differ), so the integrity check of the revision keeps reading "intact" - as the rename
    of a configuration does (``config_move.step_motor_revisions``)."""
    from motor_ai_sim import motor_revisions as MR
    try:
        path = MR._file()
    except Exception:                                       # noqa: BLE001
        return

    def _follow(doc: Any) -> int:
        lineages = doc.get("lineages") if isinstance(doc, dict) else None
        for lin in (lineages.values() if isinstance(lineages, dict) else []):
            for rev in lin.get("revisions") or []:
                if rev.get("die") != ctx.old:
                    continue
                cfg = str(rev.get("config") or "")
                if lin.get("title") == MR._title(ctx.old, cfg):
                    lin["title"] = MR._title(ctx.new, cfg)
                snap = rev.get("snapshot") if isinstance(rev.get("snapshot"), dict) else {}
                folder = MR.root() / "snapshots" / str(lin.get("id") or "") / str(rev.get("rev") or "")
                for kind, live in (("config", f"{cfg}.yaml"), ("die", "die.yaml")):
                    held = folder / f"{kind}.yaml"
                    if ctx.dry_run or not held.is_file() or snap.get(f"{kind}_sha256") != ctx.was.get(live):
                        continue
                    raw = _read_bytes(held)
                    shutil.copyfile(ctx.dst_dir / live, held)
                    ctx.undo.append(lambda p=held, b=raw: _restore_bytes(p, b))
                    rev["snapshot"] = snap = dict(snap, retaken_at=MR._now(), retaken_for=f"rename of the die '{ctx.old}'",
                                                  **{f"{kind}_sha256": MR._sha(held)})
        return MR.rename_die_in(doc, ctx.old, ctx.new)
    _json_file_rename(ctx, "motor_revisions", path, _follow, "product revision records follow the die name")


def step_production_lifecycle(ctx: Ctx) -> None:
    """Prepared / in production / finished of the productions (``<shared>/object_registry/production_lifecycle.json``)."""
    from motor_ai_sim import production_lifecycle as PL
    try:
        path = PL.store_path()
    except Exception:                                       # noqa: BLE001
        return
    try:
        _json_file_rename(ctx, "production_lifecycle", path, lambda doc: PL.rename_die_in(doc, ctx.old, ctx.new),
                          "the production state follows the die name")
    except ValueError as e:
        raise RenameBlocked(str(e)) from e


def step_display_state(ctx: Ctx) -> None:
    """Active / Parked / Archived of the productions (``<shared>/object_registry/display_state.json``) names the die."""
    from motor_ai_sim import display_state as DS
    try:
        path = DS.store_path()
    except Exception:                                       # noqa: BLE001
        return
    try:
        _json_file_rename(ctx, "display_state", path, lambda doc: DS.rename_die_in(doc, ctx.old, ctx.new),
                          "the shown state of the productions follows the die name")
    except ValueError as e:
        raise RenameBlocked(str(e)) from e


def step_die_archive(ctx: Ctx) -> None:
    """The die archive (``<shared>/object_registry/die_archive.json``): a die of one workspace (or published namespace) is
    archived under THAT workspace's key, so renaming it moves that key only.  A SHARED die is never archived (it has
    Retire), so a shared rename moves nothing here: the keys of the same name belong to other workspaces' own dies."""
    from motor_ai_sim import die_archive as DA
    if ctx.glob_scope:
        return
    try:
        path = DA.store_path()
        scope = DA._viewer()
    except Exception:                                       # noqa: BLE001
        return
    if not scope:
        return
    try:
        _json_file_rename(ctx, "die_archive", path, lambda doc: DA.rename_die_in(doc, ctx.old, ctx.new, scope),
                          "an archived die stays archived under its new name")
    except ValueError as e:
        raise RenameBlocked(str(e)) from e


# ── configuration archive (US · structure, coordinator 2026-11-22): one additive step ──
def step_config_archive_publish(ctx: Ctx) -> None:
    """FIRST step: the archived configurations are archived under the new die name before its folder exists (#820 round 3)."""
    from motor_ai_sim import config_archive as CA
    CA.publish_step(ctx, ctx.old, ctx.new, blocked=RenameBlocked)


def step_config_archive(ctx: Ctx) -> None:
    """The configuration archive (``<shared>/object_registry/config_archive.json``, keyed ``<die>/<config>``): an archived
    configuration stays archived, with its history, under the new die name."""
    from motor_ai_sim import config_archive as CA
    CA.rename_step(ctx, ctx.old, ctx.new, blocked=RenameBlocked)     # under the archive's lock, with its own undo
# ── end configuration archive ──


def step_tombstone(ctx: Ctx) -> None:
    """A RETIRED shared die (``shared_die_tombstones.json``) stays retired under its new name."""
    from motor_ai_sim import workspace as W
    try:
        path = W._tombstones_file()
    except Exception:                                       # noqa: BLE001
        return
    _json_file_rename(ctx, "tombstones", path, lambda doc: int(_rename_key(doc, ctx.old, ctx.new)),
                      "the retired state follows the die name")


def step_object_registry(ctx: Ctx) -> None:
    """The id registry (``<shared>/object_registry/registry.json``): locators follow, ids stay, the old name is an alias."""
    from motor_ai_sim import object_registry as OR
    try:
        path = OR.store_path()
    except Exception:                                       # noqa: BLE001
        return
    _json_file_rename(ctx, "object_registry", path, lambda doc: OR.rename_die_in(doc, ctx.old, ctx.new),
                      "registry locators follow the die name")


def step_flow(ctx: Ctx) -> None:
    """The flow and heat results (``<shared>/.flow``): each names the motor it belongs to, and that name is its access rule."""
    from motor_ai_sim.flow_runs import store as FS
    files = FS.retag((ctx.old, None), (ctx.new, None), dry_run=ctx.dry_run)
    if files:
        ctx.add("flow_results", FS.root(), f"{len(files)} flow result(s) follow the die name")
    if not ctx.dry_run:
        ctx.undo += [lambda p=p, b=b: _restore_bytes(p, b) for p, b in files]


def step_public_documents(ctx: Ctx) -> None:
    """The documents of the public site (``<shared>/public_documents/registry.json``): the public ids stay, their source follows."""
    from motor_ai_sim.production import public_documents as PD
    try:
        path = PD.store_path()
    except Exception:                                       # noqa: BLE001
        return
    _json_file_rename(ctx, "public_documents", path, lambda doc: PD.rename_die_in(doc, ctx.old, ctx.new),
                      "public documents follow the die name")


def step_motor_tests(ctx: Ctx) -> None:
    """The Tests store (``<shared>/motor_tests/<die>/<config>/tests.json``): same folder naming as production."""
    from motor_ai_sim.motor_tests import store as MT
    try:
        root = MT.root()
    except Exception:                                       # noqa: BLE001
        return
    from motor_ai_sim.production.store import _safe_slug
    old_dir, new_dir = root / _safe_slug(ctx.old), root / _safe_slug(ctx.new)
    if not old_dir.is_dir():
        return
    moving = old_dir != new_dir
    if moving and new_dir.exists() and any(new_dir.iterdir()):
        raise RenameBlocked(f"motor tests folder '{new_dir.name}' already exists")
    originals = {p.relative_to(old_dir): _read_bytes(p) for p in sorted(old_dir.rglob("*.json"))}
    configs = sorted(p.name for p in old_dir.iterdir() if p.is_dir())
    ctx.add("motor_tests", old_dir, (f"folder moves to '{new_dir.name}'" if moving else "records keep their folder")
            + f"; {len(configs)} configuration(s)")
    for rel, raw in originals.items():
        try:
            doc = json.loads((raw or b"{}").decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if walk_replace(doc, ctx.old, ctx.new):
            ctx.add("motor_tests", old_dir / rel, "die field")
    if ctx.dry_run:
        return
    if moving:
        if new_dir.exists():
            new_dir.rmdir()
        old_dir.rename(new_dir)
        ctx.undo.append(lambda: new_dir.rename(old_dir))
    rewrite_records(ctx, new_dir, originals, lambda doc: walk_replace(doc, ctx.old, ctx.new))
    for cfg_slug in configs:
        ctx.after.append(lambda c=cfg_slug: MT.append_audit(ctx.new, c, {
            "action": "die.rename", "from": ctx.old, "to": ctx.new, "who": ctx.actor or "system",
            "time": __import__("datetime").datetime.now().isoformat(timespec="seconds")}))


def step_cad(ctx: Ctx) -> None:
    from motor_ai_sim import model3d
    from motor_ai_sim.cad import rebuild_queue as RQ
    try:
        root = model3d.cad_root()
    except Exception:                                       # noqa: BLE001
        return
    old_dir, new_dir = root / ctx.old, root / ctx.new
    if old_dir.is_dir():
        if new_dir.exists():
            raise RenameBlocked(f"CAD model folder '{ctx.new}' already exists")
        manifests = sorted(old_dir.glob("*/manifest.json"))
        ctx.add("cad_models", old_dir, f"folder moves to '{ctx.new}' ({len(manifests)} model(s))")
        if not ctx.dry_run:
            originals = {m.relative_to(old_dir): _read_bytes(m) for m in manifests}
            old_dir.rename(new_dir)
            ctx.undo.append(lambda: new_dir.rename(old_dir))
            from motor_ai_sim import json_store
            for rel, raw in originals.items():
                try:
                    doc = json.loads((raw or b"{}").decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if walk_replace(doc, ctx.old, ctx.new):
                    p = new_dir / rel
                    json_store.atomic_write_json(p, doc)
                    ctx.undo.append(lambda p=p, b=raw: _restore_bytes(p, b))
    # rebuild requests: file name = hash of (die, config)
    qdir = Path(RQ.queue_dir(root))
    if qdir.is_dir():
        for cfg in ctx.configs or []:
            rec = RQ.read(root, ctx.old, cfg)
            if not rec:
                continue
            ctx.add("cad_rebuild_queue", RQ._path(root, ctx.old, cfg), "request re-keyed")
            if ctx.dry_run:
                continue
            old_p = Path(RQ._path(root, ctx.old, cfg))
            raw = _read_bytes(old_p)
            rec = dict(rec)
            rec["die"] = ctx.new
            RQ._write(root, rec)
            old_p.unlink()
            new_p = Path(RQ._path(root, ctx.new, cfg))
            ctx.undo.append(lambda a=old_p, b=raw, c=new_p: (_restore_bytes(a, b), _restore_bytes(c, None)))


def step_manual(ctx: Ctx) -> None:
    """Deploy-managed, read-only-for-the-app stores that still name the old die."""
    def note(store: str, path: Any, action: str) -> None:
        ctx.manual.append({"store": store, "where": str(path), "change": action})
    try:
        from motor_ai_sim import cooling_options as CO
        import yaml
        cands = []
        if CO._FILE.is_file():
            cands.append(CO._FILE)
        if CO._FILE == CO._REPO_FILE:
            from motor_ai_sim.workspace import shared_root
            sp = Path(str(shared_root())) / "cooling_options.yaml"
            if sp.is_file():
                cands.append(sp)
        for p in cands:
            dies = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("dies")
            if isinstance(dies, dict) and ctx.old in dies:
                note("cooling_options", p, f"rename the key '{ctx.old}' under dies -> '{ctx.new}'")
    except Exception:                                       # noqa: BLE001
        log.debug("die rename: cooling options probe failed", exc_info=True)
    try:
        from motor_ai_sim import passport_store as PP
        d = PP.store_dir() / ctx.old
        if d.is_dir():
            note("passports", d, f"move the folder to '{ctx.new}'")
    except Exception:                                       # noqa: BLE001
        log.debug("die rename: passport probe failed", exc_info=True)
    try:
        from motor_ai_sim import propeller_s1 as S1
        for root in S1.model_dirs():
            d = root / ctx.old
            if d.is_dir():
                note("propeller_s1", d, f"move the folder to '{ctx.new}'")
    except Exception:                                       # noqa: BLE001
        log.debug("die rename: propeller S1 probe failed", exc_info=True)


#: workspace-level steps, then the shared-catalog ones (``glob_scope``)
LOCAL_STEPS = (step_folder, step_derived_from, step_fields, step_duty_results,
               step_context, step_workspace_memory, step_catalog_cards, step_die_archive)
GLOBAL_STEPS = (step_field3d_points, step_grants, step_die_access, step_projects, step_project_files, step_production, step_shop_allocations, step_digest, step_motor_revisions, step_display_state, step_production_lifecycle, step_tombstone, step_object_registry, step_public_documents, step_motor_tests, step_flow, step_cad,
                step_manual)
#: configuration archive (coordinator 2026-11-22; round 3 of #820): the new name archived first, the old name dropped last
ARCHIVE_STEPS = (step_config_archive_publish, step_config_archive)


#: the shared-catalog stores that name a die: a WORKSPACE rename does not rewrite them, so it is refused while any names the die
LINK_STEPS = ("step_field3d_points", "step_grants", "step_die_access", "step_projects", "step_project_files", "step_production", "step_motor_revisions",
              "step_display_state", "step_production_lifecycle", "step_motor_tests", "step_flow", "step_cad")


def linked_stores(fam: Any, die: str, src_dir: Path) -> List[str]:
    """The link stores that name ``die`` (projects, production, grants, revisions, tests, CAD ...), by a dry-run plan; ``[]`` = nothing names it.  Any
    store that cannot be read RAISES (the caller treats doubt as 'linked')."""
    probe = Ctx(fam=fam, old=die, new=die + "~probe", src_dir=src_dir, dst_dir=src_dir, dry_run=True, glob_scope=True, actor="take")
    hit: List[str] = []
    for name in LINK_STEPS:
        n0 = len(probe.changes)
        globals()[name](probe)
        if len(probe.changes) > n0:
            hit.append(name.replace("step_", ""))
    return hit


def _refuse_while_linked(fam: Any, old: str, new: str, src_dir: Path, dst_dir: Path, actor: str) -> None:
    """A die of one workspace is renamed inside the workspace only (``LOCAL_STEPS``).  Projects, production, revisions, tests,
    CAD and grants key their records by the die NAME and are not rewritten, so a rename would leave them pointing at a name
    that no longer exists.  Plan every one of them (dry run, nothing written) and refuse, naming the stores, while any of
    them names the die; the dry run of the route shows the same refusal.  Asked for only by the route, for a die that exists
    in the caller's workspace ALONE: a private copy that shares its name with a SHARED die keeps the old behaviour (those
    records belong to the shared die and stay with it)."""
    probe = Ctx(fam=fam, old=old, new=new, src_dir=src_dir, dst_dir=dst_dir, dry_run=True, glob_scope=True, actor=actor)
    hit = []
    for name in LINK_STEPS:
        step = globals()[name]
        n0 = len(probe.changes)
        try:
            step(probe)
        except RenameBlocked:
            raise
        except Exception:                                   # noqa: BLE001 - a store that cannot be read names nothing we can prove
            log.debug("die rename: link probe %s failed", name, exc_info=True)
        if len(probe.changes) > n0:
            hit.append(name.replace("step_", ""))
    if hit:
        raise RenameBlocked(f"'{old}' is named by {', '.join(hit)}; a workspace die with links cannot be renamed here "
                            "(the shared stores do not follow a workspace rename)")


def run(fam: Any, old: str, new: str, *, src_dir: Path, dst_dir: Path, dry_run: bool,
        glob_scope: bool, actor: str = "", refuse_links: bool = False) -> Dict[str, Any]:
    """Rename ``old`` to ``new`` everywhere, or (``dry_run``) list where it would.  All or nothing."""
    from motor_ai_sim import users
    if glob_scope and old == getattr(users, "_BASELINE_DIE", None):
        raise RenameBlocked(
            f"'{old}' is the shared baseline motor every account is granted by default "
            "(users._BASELINE_DIE) - renaming it would remove it from every account; "
            "change the baseline first")
    try:
        from motor_ai_sim import data_publish
        mv = data_publish.active_move(old)
    except Exception:                                       # noqa: BLE001
        mv = None
    if mv:
        raise RenameBlocked(f"'{old}' is being moved between the open and private data sets "
                            f"(move {mv.get('id') or '?'}); finish or cancel the move first")
    from motor_ai_sim import config_archive as CA
    with CA.transaction_lock(glob_scope):                    # identity checks, every step and the rollback (round 3 of #820)
        return _run_locked(fam, old, new, src_dir=src_dir, dst_dir=dst_dir, dry_run=dry_run, glob_scope=glob_scope,
                           actor=actor, refuse_links=refuse_links)


def _run_locked(fam: Any, old: str, new: str, *, src_dir: Path, dst_dir: Path, dry_run: bool,
                glob_scope: bool, actor: str, refuse_links: bool) -> Dict[str, Any]:
    ctx = Ctx(fam=fam, old=old, new=new, src_dir=src_dir, dst_dir=dst_dir, dry_run=dry_run,
              glob_scope=glob_scope, actor=actor)
    steps = LOCAL_STEPS + (GLOBAL_STEPS if glob_scope else ())
    if glob_scope:
        steps = (ARCHIVE_STEPS[0],) + steps + (ARCHIVE_STEPS[1],)
    if refuse_links and not glob_scope:
        steps = steps + (step_object_registry,)                  # the ids are kept: the locator follows (review of #728)
        _refuse_while_linked(fam, old, new, src_dir, dst_dir, actor)    # a workspace rename does not carry the shared stores
    done = 0
    tok = None
    if not glob_scope and hasattr(fam, "_IN_PLACE_PARENT"):
        tok = fam._IN_PLACE_PARENT.set(str(src_dir.parent))   # a workspace die is re-saved where it is, admin or not
    try:
        for step in steps:
            step(ctx)
            done += 1
    except BaseException as exc:
        # Roll back everything that was applied, newest first.
        failures = []
        for undo in reversed(ctx.undo):
            try:
                undo()
            except Exception as uexc:                       # noqa: BLE001
                failures.append(repr(uexc))
        log.error("die rename '%s' -> '%s' FAILED in %s and was rolled back (%s)%s",
                  old, new, getattr(steps[done], "__name__", "?") if done < len(steps) else "?",
                  exc, f"; rollback problems: {failures}" if failures else "")
        if failures:
            try:
                exc.rollback_failures = failures        # the route must not claim "nothing was changed"
            except Exception:                           # noqa: BLE001
                pass
        raise
    finally:
        if tok is not None:
            fam._IN_PLACE_PARENT.reset(tok)
    if not dry_run:
        for line in ctx.after:
            try:
                line()
            except Exception:                               # noqa: BLE001 - an audit line must not undo a finished rename
                log.warning("die rename: an audit line could not be written", exc_info=True)
        try:
            from motor_ai_sim import admin_audit
            admin_audit.record(actor or "system", "die.rename", old, details={
                "to": new, "stores": sorted({c["store"] for c in ctx.changes}),
                "changes": len(ctx.changes), "manual": len(ctx.manual)})
        except Exception:                                   # noqa: BLE001
            log.warning("die rename: audit record failed", exc_info=True)
        log.info("die '%s' renamed to '%s' (%d change(s), %d manual)", old, new,
                 len(ctx.changes), len(ctx.manual))
    return {"ok": True, "die": new if not dry_run else old, "from": old, "to": new,
            "dry_run": dry_run, "scope": "shared catalog" if glob_scope else "workspace",
            "changes": ctx.changes, "manual": ctx.manual}
