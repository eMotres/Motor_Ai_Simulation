"""Small, atomic, API-safe file store for machining results."""
from __future__ import annotations
import json, os, tempfile
from pathlib import Path
from typing import Any

MONEY_WORDS = ("cost", "price", "eur", "currency", "rate", "money", "quote", "margin", "markup")

def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".machining-", dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, sort_keys=True)
            f.flush(); os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass

def read_json(path: Path, default: Any = None) -> Any:
    try:
        if path.is_symlink() or path.stat().st_size > 32 * 1024 * 1024:
            return default
        with path.open(encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError, TypeError, RecursionError): return default

def public_part(value: Any, may_see_prices: bool) -> Any:
    """Recursively remove every monetary key for callers without price rights."""
    if may_see_prices: return value
    if isinstance(value, dict):
        return {k: public_part(v, False) for k, v in value.items()
                if not any(word in str(k).lower() for word in MONEY_WORDS)}
    if isinstance(value, list): return [public_part(v, False) for v in value]
    return value
