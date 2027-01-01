"""Untimed ownership is identical to the live raster's discrete sweep."""
from types import SimpleNamespace
import numpy as np
from motor_ai_sim.machining.process.fields import _swept_level, _reference_floor, _reference_presence


def test_reference_footprint_equals_live_sweep_for_rough_and_finish():
    rng=np.random.default_rng(42)
    tip=rng.uniform(-1,5,(15,19)).astype(np.float32)
    grid=SimpleNamespace(pitch=.2,top=5.,bottom=-1.)
    order=np.arange(tip.size).reshape(tip.shape)
    layers=[(.4,0.),(.8,.2),(1.,.4)]
    floor=_reference_floor(tip,grid,layers)
    for step,levels in [(0,None),(.7,None),(.7,[5.,4.3,3.1,2.4,1.7,.3,-1.])]:
        for axial in np.arange(-1.1,5.1,.19):
            actual=_reference_presence(floor,grid,step,axial,levels)
            expected=_swept_level(tip,grid,layers,step,order,1,1000,axial,tip.size,levels)!=65535
            assert np.array_equal(actual,expected),(step,axial)
