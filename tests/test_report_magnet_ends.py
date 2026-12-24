"""The report names what the magnet loss is a share of (end effect of every piece, 2026-12-24)."""
from motor_ai_sim import report as R

SOLID = {"magnet_segmentation": {"factor": 0.61, "end_effect": "per mode", "slice_mm": 0.0, "stack_mm": 35.0, "piece_mm": 35.0}}
CUT = {"magnet_segmentation": {"factor": 0.14, "end_effect": "per mode", "slice_mm": 5.0, "stack_mm": 50.0, "width_mm": 16.0, "n_bodies": 5}}
OLD = {"magnet_segmentation": {k: v for k, v in CUT["magnet_segmentation"].items() if k != "end_effect"}}


def test_the_material_row():
    w = R._magnet_lamination_words
    assert "SOLID over the 35 mm stack" in w(SOLID) and "ends counted" in w(SOLID) and "slices" not in w(SOLID)
    assert "10 slices of 5 mm" in w(CUT) and "14 % of the loss of an uncut, endless magnet" in w(CUT)
    assert w(OLD).endswith("% of a solid magnet's loss")
