"""Cheap search refusal and campaign freeze, without a field solve."""

from motor_ai_sim.optimization import fast2d_policy as policy


def _machine():
    return {"num_slots": 24, "num_poles": 28, "wire_parallel": 1,
            "sleeve_thickness": 0, "magnet_lamination": 10}


def test_preflight_accepts_native_parallel_connection():
    assert policy.preflight(geo=_machine(),
                            winding={"layers": 1, "n_parallel": 2,
                                     "connection": "2S-2P"},
                            sim={"drive": "current", "demag": True},
                            settings={"n_sectors": 4, "element_order": 2},
                            search_profile=True) is None


def test_preflight_refuses_before_solver_for_winding_and_request():
    assert "rotor-side" in policy.preflight(geo=_machine(),
                                             sim={"torque_method": "hybrid_maxwell_ac"},
                                             search_profile=True)
    assert "positive rpm" in policy.preflight(geo=_machine(),
                                               settings={"rpm": 0},
                                               search_profile=True)
    assert "three phases" in policy.preflight(geo=_machine(),
                                               winding={"phases": 6},
                                               search_profile=True)
    assert "airgap_macro" in policy.preflight(geo=_machine(),
                                               settings={"airgap_macro": True},
                                               search_profile=True)
    assert "layer" in policy.preflight(geo=_machine(),
                                        winding={"layers": 2},
                                        search_profile=True)
    assert "P2" in policy.preflight(geo=_machine(),
                                     settings={"element_order": 1},
                                     search_profile=True)
    assert "sine" in policy.preflight(geo=_machine(),
                                       sim={"drive": "voltage"},
                                       search_profile=True)


def test_campaign_baseline_freezes_mode_and_keeps_intent(monkeypatch):
    from motor_ai_sim.routes import optimization as route
    from motor_ai_sim.simulation import geometry_2d

    monkeypatch.setattr(geometry_2d, "merge_geo_override", lambda geo, overrides: geo)

    monkeypatch.setattr(route, "get_config", lambda: {
        "geometry": _machine(), "winding": {"layers": 2},
        "simulation": {"drive": "current"},
    })

    class Request:
        fast2d = True
        run_settings = None
        n_sectors = 4
        element_order = 2
        demag = False

    mode, refusal = route._campaign_choice(Request())
    assert mode is False and "layer" in refusal
    assert "full search" in route._campaign_note(refusal)


def test_descent_start_runs_frozen_ordinary_worker_and_shows_points(monkeypatch):
    from motor_ai_sim.routes import optimization as route

    seen = []
    monkeypatch.setattr(route, "_descent_state", {"running": False})
    for name in ("_RIPPLE_PEN_LAM", "_THD_PEN", "_RUN_LIMITS", "_COG_LIMIT", "_MECH_LIMIT", "_DEMAG_LIMIT"):
        monkeypatch.setattr(route, name, dict(getattr(route, name)))

    def worker():
        assert route._campaign_fast2d() is False
        assert route._campaign_search_profile() is False
        seen.append("worker")

    monkeypatch.setattr(route, "_refuse_die_defining", lambda req: None)
    monkeypatch.setattr(route, "_campaign_choice", lambda req: (False, "two winding layers"))
    monkeypatch.setattr(route, "prepare_descent", lambda req: {
        "var_specs": [{"name": "air_gap"}], "init_state": {"running": True, "points": [
            {"sampling_quality": "standard", "id": "ordinary"}]},
        "worker": worker, "args": (), "kwargs": {},
        "response": {"started": True}, "ripple_pen0": 1.0,
        "thd_pen": (0.0, 0.0), "run_limits": None,
    })
    monkeypatch.setattr(route._WSP, "bind", lambda fn: fn)
    monkeypatch.setattr(route._JOBS, "as_job", lambda *a, **k: lambda fn: fn)
    monkeypatch.setattr(route, "_bind_run_settings", lambda fn: fn)
    original_bind = route._bind_fast2d

    def bind(fn, mode):
        seen.append(("mode", mode))
        return original_bind(fn, mode)

    monkeypatch.setattr(route, "_bind_fast2d", bind)

    class Thread:
        def __init__(self, target, args=(), kwargs=None, **_):
            self.target, self.args, self.kwargs = target, args, kwargs or {}

        def start(self):
            self.target(*self.args, **self.kwargs)

    monkeypatch.setattr(route.threading, "Thread", Thread)
    route._descent_state["running"] = False
    route.descent_start(route.DescentRequest(fast2d=True))
    assert ("mode", False) in seen and "worker" in seen
    state = route._public_campaign_state(route._descent_state)
    assert state["fast2d_refusal"] == "two winding layers"
    assert state["fast2d_intent"] is True
    assert state["points"] == [{"sampling_quality": "standard", "id": "ordinary"}]


def test_off_choice_does_not_read_config_or_preflight(monkeypatch):
    from motor_ai_sim.routes import optimization as route

    def forbidden(*args, **kwargs):
        raise AssertionError("ordinary campaign entered fast preflight")

    monkeypatch.setattr(route, "get_config", forbidden)
    monkeypatch.setattr(route._fast2d, "preflight", forbidden)
    assert route._campaign_choice(route.DescentRequest(fast2d=False)) == (False, None)


def test_campaign_preflight_uses_the_requested_operating_speed(monkeypatch):
    from types import SimpleNamespace
    from motor_ai_sim.routes import optimization as route
    from motor_ai_sim.simulation import geometry_2d

    monkeypatch.setattr(geometry_2d, "merge_geo_override", lambda geo, overrides: geo)
    monkeypatch.setattr(route, "get_config", lambda: {
        "geometry": _machine(), "winding": {"layers": 1, "n_parallel": 2},
        "simulation": {"rpm": 0},
    })
    request = SimpleNamespace(fast2d=True, run_settings=None, n_sectors=4,
                              operating_point=SimpleNamespace(rpm=1200))
    assert route._campaign_choice(request) == (True, None)
    request.operating_point.rpm = 0
    assert "positive rpm" in route._campaign_choice(request)[1]
    assert route._campaign_choice(request, {"rpm": 1200}) == (True, None)
