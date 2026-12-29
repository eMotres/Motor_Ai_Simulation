"""Read-only inventory of project CAD profile drift against die/config YAML.

No application import, network request, or file write is performed. Output
is stdout only. The optional --catalogue accepts a dies directory or JSON.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

_POLICY = Path(__file__).resolve().parents[1] / "src" / "motor_ai_sim" / "cad" / "profile_lock.py"
_spec = importlib.util.spec_from_file_location("profile_lock_inspector", _POLICY)
if _spec is None or _spec.loader is None:
    raise SystemExit("Profile policy is unavailable")
policy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(policy)


def _safe_child(root: Path, name: str) -> Path | None:
    if root.is_symlink():
        return None
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return None
    child = root / name
    if child.is_symlink() or not child.resolve().is_relative_to(root.resolve()):
        return None
    return child


def _yaml(path: Path) -> dict:
    import yaml
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError("invalid catalogue YAML") from exc
    return data if isinstance(data, dict) else {}


def _config_name(row: dict) -> str | None:
    cfg = row.get("config") or row.get("configs")
    if isinstance(cfg, str):
        return cfg
    if isinstance(cfg, dict):
        if isinstance(row.get("config"), str):
            return row["config"]
        return next((str(k) for k in cfg), None)
    if isinstance(cfg, list):
        return next((str(k) for k in cfg if isinstance(k, str)), None)
    return None


def _catalogue(root: Path, die: str | None, config: str | None) -> tuple[dict, str | None]:
    if not die:
        return {}, "model names no die"
    if root.is_file() and root.suffix.lower() == ".json":
        try:
            data = json.loads(root.read_text(encoding="utf-8"))
            item = data.get(die, {}) if isinstance(data, dict) else {}
            values = item.get("geometry", item) if isinstance(item, dict) else {}
            if not isinstance(values, dict) or not values:
                return {}, "catalogue reference unavailable"
            if config and isinstance(item, dict):
                cfg = item.get(config)
                if not isinstance(cfg, dict):
                    return {"geometry": values}, "no configuration in the catalogue"
                if isinstance(cfg, dict):
                    values = {**values, **cfg.get("geometry_overrides", cfg)}
            return {"geometry": values}, None if values else "catalogue reference unavailable"
        except (OSError, ValueError):
            return {}, "catalogue reference unreadable"
    die_dir = _safe_child(root, die)
    if die_dir is None:
        return {}, "catalogue die path unsafe"
    die_file = die_dir / "die.yaml"
    if die_file.is_symlink() or not die_file.is_file():
        return {}, "catalogue die unavailable"
    try:
        die_doc = _yaml(die_file)
        values = die_doc.get("geometry") or {}
        if not isinstance(values, dict) or not values:
            return {}, "catalogue geometry unavailable"
        values = dict(values)
        if config:
            cfg_file = _safe_child(die_dir, config + ".yaml")
            if cfg_file is None or not cfg_file.is_file():
                return {"geometry": values}, "no configuration in the catalogue"
            cfg_doc = _yaml(cfg_file)
            overrides = cfg_doc.get("geometry_overrides") or {}
            if not isinstance(overrides, dict):
                return {}, "catalogue configuration geometry unavailable"
            values.update(overrides)
        return {"geometry": values}, None
    except (OSError, UnicodeError, ValueError) as exc:
        return {}, "catalogue reference unreadable: %s" % type(exc).__name__


def _models_root(workspace: Path) -> Path:
    candidates = (workspace / "cad_editor" / "project_models",
                  workspace / "project_models")
    for candidate in candidates:
        if not candidate.is_dir() or candidate.is_symlink():
            continue
        if any(part.is_symlink() for part in (candidate.parent, candidate)):
            continue
        if candidate.resolve().is_relative_to(workspace.resolve()):
            return candidate
    raise ValueError("project models directory is unavailable or unsafe")


def _latest(model_dir: Path) -> Path | None:
    versions = [p for p in model_dir.iterdir()
                if p.is_file() and not p.is_symlink()
                and re.fullmatch(r"v\d{4}\.sc", p.name)]
    return max(versions, key=lambda p: p.name) if versions else None


def _named_values(metadata: dict, design: dict) -> list[tuple[str, str, dict]]:
    """Configuration values in model.json and in the stored SolidCraft table."""
    out = []
    configs = metadata.get("configs")
    if isinstance(configs, dict):
        for name, values in configs.items():
            if isinstance(name, str) and isinstance(values, dict):
                out.append(("model.json", name, values))
    table = design.get("configs")
    if isinstance(table, dict):
        columns, rows = table.get("columns"), table.get("rows")
        if isinstance(columns, list) and isinstance(rows, list):
            names = [c.get("param") if isinstance(c, dict) else None for c in columns]
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("name"), str) and isinstance(row.get("cells"), list):
                    cells = row["cells"]
                    if len(cells) == len(names):
                        out.append(("document", row["name"],
                                    {key: cells[i] for i, key in enumerate(names)
                                     if isinstance(key, str)}))
    return out


def inspect(workspace: Path, catalogue: Path, model_map: dict | None = None) -> list[dict]:
    """Return one row per model; every input is read without following links."""
    root = _models_root(workspace)
    rows = []
    for folder in sorted(root.iterdir(), key=lambda p: p.name):
        if not folder.is_dir() or folder.is_symlink():
            continue
        record = folder / "model.json"
        if not record.is_file() or record.is_symlink():
            continue
        name = folder.name
        row = {"model": name, "die": None, "config": None, "no_die": True,
               "version": None, "differences": [], "warning": None, "status": "same"}
        try:
            metadata = json.loads(record.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                raise ValueError("model record is not an object")
            row["die"] = metadata.get("die") if isinstance(metadata.get("die"), str) else None
            row["config"] = _config_name(metadata)
            mapped = model_map.get(name) if isinstance(model_map, dict) else None
            mapped_applied = False
            if not row["die"] and isinstance(mapped, dict):
                if isinstance(mapped.get("die"), str):
                    row["die"] = mapped["die"]
                    mapped_applied = True
                    row["config"] = (mapped.get("config") if isinstance(mapped.get("config"), str)
                                     else None)
            row["no_die"] = not bool(row["die"])
            version = _latest(folder)
            if version is None:
                raise ValueError("no stored version")
            row["version"] = version.name
            design = policy.parse_design(version)
            catalogue_doc, warning = _catalogue(catalogue, row["die"], row["config"])
            row["warning"] = warning
            if catalogue_doc:
                effective = dict(metadata)
                effective["die"] = row["die"]
                if mapped_applied:
                    effective.pop("configs", None)
                    effective.pop("config", None)
                    if row["config"]:
                        effective["config"] = row["config"]
                if warning == "no configuration in the catalogue":
                    effective.pop("config", None)
                    effective.pop("configs", None)
                row["differences"] = policy.catalogue_differences(effective, design, catalogue_doc)
                if policy.LOCKED_DERIVED_KEYS & policy.parameters(design).keys():
                    note = "derived catalogue values are not compared; source dimensions are compared"
                    row["warning"] = (row["warning"] + "; " if row["warning"] else "") + note
                for source, cfg_name, values in _named_values(metadata, design):
                    if not values:
                        continue
                    cfg_doc, cfg_warning = _catalogue(catalogue, row["die"], cfg_name)
                    if cfg_warning and cfg_warning != "no configuration in the catalogue":
                        row["warning"] = (row["warning"] + "; " if row["warning"] else "") + cfg_name + ": " + cfg_warning
                        continue
                    if cfg_warning:
                        row["warning"] = (row["warning"] + "; " if row["warning"] else "") + cfg_name + ": " + cfg_warning
                    reference = policy.parameters(cfg_doc)
                    base_values = policy.parameters(design)
                    context = {**base_values, **values}
                    affected = {key for key in values if key in policy.LOCKED_KEYS}
                    for key, expression in base_values.items():
                        if key in policy.LOCKED_KEYS and isinstance(expression, str):
                            if set(re.findall(r"\b[A-Za-z_][A-Za-z_0-9]*\b", expression)) & values.keys():
                                affected.add(key)
                    present = {key: reference[key] for key in affected if key in reference}
                    row_meta = {"die": row["die"]}
                    if not cfg_warning:
                        row_meta["config"] = cfg_name
                    for item in policy.catalogue_differences(row_meta,
                                                              {"parameters": context},
                                                              {"geometry": present}):
                        row["differences"].append({**item, "key": "%s:%s:%s" %
                                                   (source, cfg_name, item["key"])})
            if row["differences"]:
                row["status"] = "different"
            elif not catalogue_doc:
                row["status"] = "unknown"
        except (OSError, UnicodeError, ValueError, policy.ProfileLockError) as exc:
            row["warning"] = "model/version unreadable: %s" % exc
            row["status"] = "unknown"
        rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only project CAD profile inventory")
    parser.add_argument("workspace", type=Path, help="workspace root holding cad_editor/project_models")
    parser.add_argument("--catalogue", type=Path, help="dies directory or catalogue JSON (default: workspace/dies)")
    parser.add_argument("--json", action="store_true", help="machine-readable rows")
    parser.add_argument("--map", dest="map_file", type=Path,
                        help="JSON model-id to die/config fallback map")
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    catalogue = args.catalogue.resolve() if args.catalogue else workspace / "dies"
    try:
        model_map = None
        if args.map_file:
            try:
                model_map = json.loads(args.map_file.resolve().read_text(encoding="utf-8"))
                if not isinstance(model_map, dict):
                    raise ValueError("map must be an object")
            except (OSError, ValueError) as exc:
                parser.error("invalid --map: %s" % exc)
        rows = inspect(workspace, catalogue, model_map)
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            print("%s %s: die=%s config=%s%s" %
                  (row["model"], row["version"] or "(no version)",
                   row["die"] or "(none)", row["config"] or "(none)",
                   " [no die]" if row["no_die"] else ""))
            for item in row["differences"]:
                print("  %s: model=%s, catalogue=%s" %
                      (item["key"], item["model"], item["catalogue"]))
            if row["status"] == "same":
                print("  same")
            if row["warning"]:
                print("  %s" % row["warning"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
