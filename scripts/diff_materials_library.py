"""READ-ONLY comparison of the repo's materials library with the shared (live) one (owner 2026-12-05: the two have diverged).

The app reads ``<shared>/materials_library.yaml`` when it exists and the repo's ``config/materials_library.yaml`` otherwise (``materials._lib_path``); nothing copies the
one into the other.  This script writes NOTHING and syncs NOTHING.  Per category (steel, magnet, conductor, insulator, coolant) it lists the cards that exist only in the
repo, only in the shared file, and the ones in both that DIFFER (which fields; texts of provenance / description are listed apart from the physical fields).  For the magnets
it also answers, for every former per-temperature card of the shared file (``N52UH_150C`` ...), whether the repo's 20 C card of that grade, derived at that temperature, gives the
same Br, HcJ and knee - the differences in percent (the 2026-10-30 migration, docs/MAGNET_CARDS_20C_2026-10-30.md).

    docker exec -w /app deploy-api-green-1 env PYTHONPATH=/app/src python scripts/diff_materials_library.py [--shared /srv/motres/shared/materials_library.yaml] [--repo config/materials_library.yaml] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

CATEGORIES = ("steel", "magnet", "conductor", "insulator", "coolant")
#: texts about a card, not what the solver reads: a difference here alone is "documentation only"
DOC_KEYS = frozenset({"prov", "sources", "source_note", "description", "source", "notes", "note"})
REL_TOL = 1e-9


def load(path: Path) -> Dict[str, Dict[str, Any]]:
    import yaml
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {c: (data.get(c) if isinstance(data.get(c), dict) else {}) for c in CATEGORIES}


def same(a: Any, b: Any) -> bool:
    """Equal values, numbers to a relative 1e-9 (a YAML 1e6 and 1000000 are the same card)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=REL_TOL, abs_tol=1e-12)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def compare_cards(repo: Dict[str, Any], shared: Dict[str, Any]) -> Dict[str, Any]:
    """``{only_repo, only_shared, differ: {name: {physical: [keys], documentation: [keys]}}}`` for one category."""
    out: Dict[str, Any] = {"only_repo": sorted(set(repo) - set(shared)), "only_shared": sorted(set(shared) - set(repo)), "differ": {}}
    for name in sorted(set(repo) & set(shared)):
        a, b = repo[name] or {}, shared[name] or {}
        keys = sorted(set(a) | set(b))
        diff = [k for k in keys if not same(a.get(k), b.get(k))]
        if diff:
            out["differ"][name] = {"physical": [k for k in diff if k not in DOC_KEYS], "documentation": [k for k in diff if k in DOC_KEYS]}
    return out


def _pct(new: Optional[float], old: Optional[float]) -> Optional[float]:
    return None if new is None or not old else round(100.0 * (new - old) / old, 4)


def former_magnet_cards(repo_magnets: Dict[str, Any], shared_magnets: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """For each former ``<grade>_<T>C`` card the shared file holds: what the repo's grade card derived at T gives against it (Br, HcJ = the solver's knee, Hc), the differences in %."""
    from motor_ai_sim import materials as M
    rows = []
    for name, (grade, temp) in sorted({**M.LEGACY_MAGNET_CARDS, **(extra or {})}.items()):
        row: Dict[str, Any] = {"former_card": name, "grade": grade, "temperature_c": temp, "in_shared": name in shared_magnets, "grade_in_repo": grade in repo_magnets}
        if name in shared_magnets and grade in repo_magnets:
            live = M._parse_magnet(name, shared_magnets[name])
            derived = M._parse_magnet(grade, repo_magnets[grade]).at_temperature(temp)
            lk, dk = live.h_knee, derived.h_knee
            row.update({
                "Br": {"shared": live.Br, "repo_derived": derived.Br, "diff_pct": _pct(derived.Br, live.Br)},
                "HcJ_knee_kA_m": {"shared": None if lk is None else abs(lk) / 1000.0, "repo_derived": None if dk is None else abs(dk) / 1000.0,
                                  "diff_pct": _pct(None if dk is None else abs(dk), None if lk is None else abs(lk))},
                "Hc": {"shared": live.Hc, "repo_derived": derived.Hc, "diff_pct": _pct(derived.Hc, live.Hc)},
            })
        rows.append(row)
    return rows


def report(repo_path: Path, shared_path: Path, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    repo, shared = load(repo_path), load(shared_path)
    out: Dict[str, Any] = {"repo": str(repo_path), "shared": str(shared_path), "categories": {c: compare_cards(repo[c], shared[c]) for c in CATEGORIES}}
    out["former_magnet_cards"] = former_magnet_cards(repo["magnet"], shared["magnet"], extra)
    return out


def render(r: Dict[str, Any]) -> str:
    lines = ["materials library: repo %s" % r["repo"], "                   shared %s" % r["shared"], ""]
    for cat, c in r["categories"].items():
        lines.append("[%s]  only in repo: %s | only in shared: %s | differ: %d" % (cat, ", ".join(c["only_repo"]) or "-", ", ".join(c["only_shared"]) or "-", len(c["differ"])))
        for name, d in c["differ"].items():
            lines.append("    %s: %s%s" % (name, "physical: " + ", ".join(d["physical"]) if d["physical"] else "documentation only",
                                           (" | documentation: " + ", ".join(d["documentation"])) if d["physical"] and d["documentation"] else ""))
    lines += ["", "[former per-temperature magnet cards of the shared file vs the repo's 20 C card derived at that temperature]"]
    for f in r["former_magnet_cards"]:
        if not f["in_shared"]:
            lines.append("    %-12s not in the shared file" % f["former_card"])
        elif not f["grade_in_repo"]:
            lines.append("    %-12s the repo has no %s card" % (f["former_card"], f["grade"]))
        else:
            lines.append("    %-12s -> %s @ %g C:  Br %+.3f %%  | HcJ (knee) %s %%  | Hc %+.3f %%" % (
                f["former_card"], f["grade"], f["temperature_c"], f["Br"]["diff_pct"] or 0.0,
                "n/a" if f["HcJ_knee_kA_m"]["diff_pct"] is None else "%+.3f" % f["HcJ_knee_kA_m"]["diff_pct"], f["Hc"]["diff_pct"] or 0.0))
    return "\n".join(lines)


def main(argv: List[str]) -> int:
    root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(root / "config" / "materials_library.yaml"))
    ap.add_argument("--shared", help="the live library (default: <shared root>/materials_library.yaml)")
    ap.add_argument("--former", action="append", default=[], metavar="NAME=GRADE@T",
                    help="compare one more former card, e.g. F52SH_150C=F52SH@150 (the repeatable way to ask before a name is in materials.LEGACY_MAGNET_CARDS)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    shared = a.shared
    if not shared:
        from motor_ai_sim.workspace import shared_root
        shared = str(Path(str(shared_root())) / "materials_library.yaml")
    if not Path(shared).is_file():
        print("no shared library at %s: the app reads the repo's copy" % shared)
        return 0
    extra: Dict[str, Any] = {}
    for spec in a.former:
        name, _, rest = spec.partition("=")
        grade, _, temp = rest.partition("@")
        extra[name.strip()] = (grade.strip(), float(temp))
    r = report(Path(a.repo), Path(shared), extra)
    print(json.dumps(r, indent=1, ensure_ascii=False) if a.json else render(r))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
