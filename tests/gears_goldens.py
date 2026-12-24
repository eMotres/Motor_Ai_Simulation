"""Rewrites the response digests in test_gears_fma_input.py and test_gears_fsh_input.py.

Use it only after a change of the numbers that is meant and explained:
    PYTHONPATH=src:. python tests/gears_goldens.py
The request digests are never rewritten: a changed request record is a changed stored format.
"""
import re
from pathlib import Path

from tests import test_gears_fma_input as fma
from tests import test_gears_fsh_input as fsh

HERE = Path(__file__).resolve().parent


def rewrite(path, cases):
    text = path.read_bytes().decode("utf-8")
    for name, request in cases:
        new = fma.digest(fma.settled(request.execute().to_dict()))
        pattern = re.compile(r"('" + re.escape(name) + r"': \{'request': '[0-9a-f]{64}', 'response': ')[0-9a-f]{64}(')")
        text, count = pattern.subn(lambda m: m.group(1) + new + m.group(2), text)
        assert count == 1, name
    path.write_bytes(text.encode("utf-8"))


if __name__ == "__main__":
    rewrite(HERE / "test_gears_fma_input.py", fma.legacy_cases())
    rewrite(HERE / "test_gears_fsh_input.py", fsh.fsh_absent_cases())
    print("rewritten")
