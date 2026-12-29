"""Source-level checks for the fast campaign note wiring.

These checks deliberately avoid importing the application or running a solver.
"""

from pathlib import Path


ROOT = Path(__file__).parents[1]
SOURCE = ROOT / "src" / "motor_ai_sim" / "routes" / "optimization.py"


def _source():
    return SOURCE.read_text(encoding="utf-8")


def test_campaign_note_distinguishes_refusal_and_success():
    source = _source()
    assert 'Fast search is unavailable for this machine, so the full search is running.' in source
    assert 'In tested machines, fast search overstates shaft loss because it omits the ' in source
    assert 'stator reaction, so this loss estimate is conservative.' in source


def test_success_note_only_attaches_for_enabled_mode_and_stale_note_is_cleared():
    source = _source()
    assert 'elif _mode:\n        plan["init_state"]["fast2d_note"] = _campaign_note(None)' in source
    assert '({"fast2d_note": _campaign_note(None)} if _mode else {})' in source
    assert source.count('"fast2d_intent", "fast2d_refusal", "fast2d_note"') >= 2
