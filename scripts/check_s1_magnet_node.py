#!/usr/bin/env python3
"""List the stored coupled continuous ratings (S1) whose MAGNET node stands far below the magnet temperature of the 2-D map they were fitted to.

``python scripts/check_s1_magnet_node.py <duty_results.json> [--threshold-k 20]``   (read only; nothing is written)

Why (2026-12-11, a ferrite rotor): the network's magnet-to-rotor link was fitted as ``P_magnet_eddy / (T_magnet - T_rotor)`` of the map's means - 0.145 W over
1.2 K = 0.12 W/K, three hundred times below the closed form - and the S1 march stopped with the magnet node near its start temperature while the rotor was
at 193 C (magnet 57.6 C against the map's 193.6 C).  The final electromagnetic pass then ran at the magnet node's temperature.  Fixed in
``thermal_duty_cycle`` / ``coupled_continuous_rating``; a stored rating that carries the signature (``network.map_means_c.magnet`` minus
``node_means_c.magnet`` above the threshold) is listed here so its owner can recompute it.  Exit code 1 when a hit is found.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterator, Tuple


def _walk(o: Any, path: str = "") -> Iterator[Tuple[str, dict]]:
    if isinstance(o, dict):
        if isinstance(o.get("node_means_c"), dict) and isinstance(o.get("network"), dict):
            yield path, o
        for k, v in o.items():
            yield from _walk(v, f"{path}/{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _walk(v, f"{path}/{i}")


def scan(doc: Any, threshold_k: float = 20.0) -> list:
    hits = []
    for path, cr in _walk(doc):
        try:
            node = float(cr["node_means_c"]["magnet"])
            mapped = float(cr["network"]["map_means_c"]["magnet"])
        except (KeyError, TypeError, ValueError):
            continue
        if mapped - node > threshold_k:
            hits.append({"path": path, "node_magnet_c": node, "map_magnet_c": mapped, "gap_k": round(mapped - node, 1),
                         "m_r": (cr["network"].get("link_kinds") or {}).get("m_r"),
                         "magnet_temp_of_the_final_pass_c": ((cr.get("em_passes") or [{}])[-1].get("point") or {}).get("magnet_temp_c") if isinstance(cr.get("em_passes"), list) else None})
    return hits


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("ledger", type=Path)
    ap.add_argument("--threshold-k", type=float, default=20.0)
    a = ap.parse_args(argv)
    hits = scan(json.loads(a.ledger.read_text(encoding="utf-8")), a.threshold_k)
    for h in hits:
        print(json.dumps(h, ensure_ascii=False))
    print(f"{len(hits)} stored rating(s) with the magnet node more than {a.threshold_k:g} K below its map")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
