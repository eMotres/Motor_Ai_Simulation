import math
import numpy as np
import pytest

from motor_ai_sim.machining.process.helix_contact import helix_contact


def helix(sweep=4*math.pi, z0=2., z1=-2.):
    return {'kind':'helix','motion':'cut','level':0,'start_mm':[10.,0.,z0],
            'end_mm':[10*math.cos(sweep),10*math.sin(sweep),z1],
            'center_xy_mm':[0.,0.],'sweep_rad':sweep}


def one(p,x,y,axial,radius=1.,offset=0.,flute=10.):
    hit,time=helix_contact(p,np.array([[x]]),np.array([[y]]),axial,radius,offset,flute)
    return bool(hit[0,0]),float(time[0,0])


@pytest.mark.parametrize('sweep', [4*math.pi,-4*math.pi])
def test_first_xy_contact_occurs_before_nearest_approach(sweep):
    p=helix(sweep=sweep,z0=0.,z1=0.)
    x,y=0.,10. if sweep>0 else -10.
    hit,t=one(p,x,y,0.)
    halfwidth=math.acos(199./200.)
    assert hit
    assert t==pytest.approx((math.pi/2-halfwidth)/abs(sweep))
    assert t < (math.pi/2)/abs(sweep)


def test_descending_helix_chooses_first_turn_after_axial_layer_becomes_active():
    p=helix(sweep=6*math.pi,z0=3.,z1=-3.)
    # Axial slice z=0 becomes active at t=.5, when the cutter is at angle 3π.
    hit,t=one(p,0.,10.,0.,radius=1.)
    halfwidth=math.acos(199./200.)
    assert hit
    assert t==pytest.approx(.5+(3*math.pi/2-halfwidth)/(6*math.pi))


def test_ascending_helix_stops_at_axial_limit_and_rejects_late_disk():
    p=helix(sweep=math.pi,z0=-1.,z1=1.)
    assert one(p,-10/math.sqrt(2),10/math.sqrt(2),0.,radius=.1)[0] is False
    hit,t=one(p,10.,0.,0.,radius=.1)
    assert hit and t==pytest.approx(0.)


def test_axis_singularity_and_endpoint_contact():
    p=helix(sweep=.1,z0=0.,z1=0.)
    hit,t=one(p,0.,0.,0.,radius=10.)
    assert hit and t==0.
    assert not one(p,0.,0.,0.,radius=9.9)[0]
    qangle=.14
    hit,t=one(p,10*math.cos(qangle),10*math.sin(qangle),0.,radius=.5)
    assert hit and 0.<t<1.


def test_finite_flute_extent_stops_contact_after_tip_descends_too_far():
    p=helix(sweep=2*math.pi,z0=2.,z1=-2.)
    theta=1.8*math.pi
    assert not one(p,10*math.cos(theta),10*math.sin(theta),0.,radius=.1,flute=1.)[0]
    assert one(p,10*math.cos(theta),10*math.sin(theta),0.,radius=.1,flute=10.)[0]
    with pytest.raises(ValueError):
        one(p,10.,0.,0.,offset=-.01)


def test_dense_sample_reference_brackets_analytic_first_contact():
    rng=np.random.default_rng(108)
    for sweep,z0,z1,axial in ((4*math.pi,2.,-2.,0.),(-3*math.pi,-2.,2.,0.),
                              (math.pi,0.,0.,0.)):
        p=helix(sweep,z0,z1)
        for _ in range(8):
            theta=float(rng.uniform(-math.pi,math.pi))
            radial=float(rng.uniform(9.2,10.8))
            x,y=radial*math.cos(theta),radial*math.sin(theta)
            hit,t=one(p,x,y,axial,radius=.9)
            samples=np.linspace(0.,1.,100_001)
            active=(z0+(z1-z0)*samples<=axial+1e-10)&(z0+(z1-z0)*samples>=axial-10.-1e-10)
            dist=(10*np.cos(sweep*samples)-x)**2+(10*np.sin(sweep*samples)-y)**2
            dense=np.flatnonzero(active & (dist<=.9**2+1e-10))
            assert hit == bool(len(dense))
            if len(dense):
                assert t <= samples[dense[0]]+1e-8
                assert samples[dense[0]]-t <= 1.1e-5

