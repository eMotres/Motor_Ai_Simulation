"""Native static demagnetization settlement gate checks."""

import math


def test_static_agreement_requires_native_per_magnet_mean_rule():
    from motor_ai_sim.routes.optimization import _static_agreement

    base = {
        "settled": True,
        "screen_agrees": True,
        "passes": 3,
        "max_delta_br": 0.0004,
        "tolerance_br": 1e-3,
        "per_magnet_mean_max": 0.0008,
        "rule": "per_magnet_mean",
    }
    row = {"res": {"static_demag_state": base,
                    "demag_static_screen": {"settled_static": True}}}
    assert _static_agreement(row)["all_required_true"] is True

    for changed in (
        {**base, "rule": "max_element"},
        {**base, "tolerance_br": 2e-3},
        {**base, "per_magnet_mean_max": -1e-4},
        {**base, "per_magnet_mean_max": False},
        {**base, "per_magnet_mean_max": math.nan},
        {**base, "per_magnet_mean_max": math.inf},
        {**base, "per_magnet_mean_max": 1.001e-3},
        {**base, "tolerance_br": False},
        {k: v for k, v in base.items() if k != "per_magnet_mean_max"},
        {k: v for k, v in base.items() if k != "rule"},
    ):
        assert not _static_agreement({"res": {
            "static_demag_state": changed,
            "demag_static_screen": {"settled_static": True},
        }})["all_required_true"]

    # The native rule judges magnet means, even when a corner element creeps.
    at_limit = {**base, "per_magnet_mean_max": 1e-3,
                "max_delta_br": 2e-3, "final_screen_max_delta_br": 2e-3}
    assert _static_agreement({"res": {
        "static_demag_state": at_limit,
        "demag_static_screen": {"settled_static": True},
    }})["all_required_true"] is True
