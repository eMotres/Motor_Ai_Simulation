"""What differs between the STEP of a SolidCraft model and the present assembly of the motor.

  python -m motor_ai_sim.production.solidcraft_compare model.step present.step [--out compare.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

from motor_ai_sim.production import model_compare as MC


def differences(present: List[dict], new: List[dict]) -> Dict[str, Any]:
    """Counts of ``production.model_compare`` and the bodies that differ, grouped by name and volume."""
    r = MC.compare(present, new)

    def groups(rows: List[dict]) -> List[dict]:
        c = Counter((x["label"].split(":")[0] or (x["path"] or [""])[-1].split(":")[0], round(x["volume"], 1)) for x in rows)
        return [dict(name=n, volume_mm3=v, count=k) for (n, v), k in sorted(c.items(), key=lambda t: -t[0][1])]

    total = lambda rows: round(sum(x["volume"] for x in rows), 2)      # noqa: E731
    return dict(present=dict(bodies=len(present), volume_mm3=total(present)), new=dict(bodies=len(new), volume_mm3=total(new)),
                equal=len(r["unchanged"]), changed=groups(r["changed"]), only_new=groups(r["added"]), only_present=groups(r["removed"]))


def main(argv=None) -> int:
    from motor_ai_sim.production import step_glb

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("new")
    ap.add_argument("present")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    text = json.dumps(differences(*(MC.solid_rows(p, step_glb.names_colours(p)) for p in (a.present, a.new))), indent=1, ensure_ascii=False)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
