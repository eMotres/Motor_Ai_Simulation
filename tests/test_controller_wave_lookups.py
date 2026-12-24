"""The diode drop of the drawn waveform takes a fixed number of card look-ups."""
from __future__ import annotations

import numpy as np
import pytest

from motor_ai_sim.inverter import devices as dv
from motor_ai_sim.inverter import waveforms as wf
from motor_ai_sim.inverter.losses import solve_controller


def test_the_ladder_reads_the_cards_own_curve():
    c = dv.get_device("IMCQ120R004M2H")
    n = []

    def f(x):
        n.append(x)
        return c.v_sd_V(x, 125.0, 0.0)
    x = np.linspace(0.0, 280.0, 5001)
    got = wf.on_ladder(f, x)
    assert len(n) == 257
    want = np.array([c.v_sd_V(float(v), 125.0, 0.0) for v in x])
    assert np.max(np.abs(got - want)[x > 10.0]) < 0.02             # of about 4 V
    assert np.max(np.abs(got - want)) < 0.15                       # at the knee, first amperes


@pytest.mark.parametrize("device, reader", [("IMCQ120R004M2H", ("v_sd_V", "v_sd_spice_V")),
                                            ("2MBI800XNE120-50", ("v_f_V",))])
def test_a_solve_does_not_look_up_every_sample(monkeypatch, device, reader):
    calls = [0]
    cls = type(dv.get_device(device))
    for name in reader:
        real = getattr(cls, name)

        def spy(self, *a, _real=real, **k):
            calls[0] += 1
            return _real(self, *a, **k)
        monkeypatch.setattr(cls, name, spy)
    solve_controller(dict(
        standalone=True, device=device, v_dc_V=800.0, i_phase_rms_A=150.0, f_elec_hz=50.0,
        f_carrier_hz=5000.0, modulation_index=0.3, power_factor=0.95, dead_time_us=2.0,
        cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0}))
    assert calls[0] < 5000                       # 40 000 samples per leg are drawn
