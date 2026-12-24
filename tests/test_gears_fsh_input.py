"""Supplied shaft/pin misalignment: compatibility, contract and arithmetic."""
import math
from dataclasses import replace
import pytest
from motor_ai_sim.gears import (
    GearSpec, PlanetaryStageSpec, GearboxRequest, GearboxResponse, FieldValidationError,
    DutySpectrum, DutyBin, analyze_pair, compute_mesh_forces, compute_iso6336_load_factors,
)
from tests.test_gears_fma_input import legacy_cases, digest, settled, stage_for, gear


def fsh_absent_cases():
    for name, request in legacy_cases():
        for value in (None, 0., 10.):
            stage = request.stages[0]
            fields = ({"f_ma_um": value} if hasattr(stage, "f_ma_um") else
                      {"sun_planet_f_ma_um": value, "planet_ring_f_ma_um": value})
            yield f"{name}_fma_{value}", replace(request, stages=[replace(stage, **fields)])
    g = lambda z, **kw: GearSpec(z, .6, 10.5, tooth_thickness_allowance_mm=.02, **kw)
    robot = PlanetaryStageSpec("robot_joint", g(20), g(40), g(100, is_internal=True), stage_id="robot_stage2")
    for value in (None, 0., 1., 10.):
        yield f"robot930_fma_{value}", GearboxRequest(
            [replace(robot, sun_planet_f_ma_um=value, planet_ring_f_ma_um=value)],
            request_id="robot_example", input_speed_rpm=600., torque_Nm=40., torque_at="output",
            lubricant="ROBOT_GREASE_NLGI1_PAO")


# Captured from merged #930, commit 30cf8a12, before production source changes.
FSH_ABSENT_GOLDENS = {'reviewer_6_fma_None': {'request': '31fcab9efea14df688a4184a358e32d11d54f2c5562df1378edd18e792a68193', 'response': '9c24551d5527bc346c75a12c9422b6930c8d9ebdb986d16273b81cc797811d55'}, 'reviewer_6_fma_0.0': {'request': '634d8ffc800936ddbf424bce81d1fb0adaf73fcc250692e06e92126229039eb2', 'response': 'd59757d695430fa011e51cb7f51a9ccfed333a57a0883fb625cf569aeb18f91d'}, 'reviewer_6_fma_10.0': {'request': '6ff5ded6142445a6327b486656ce067a8c9beabbaccb7dcf7de78f3606b98a9d', 'response': 'fb794a526159014f67b4d2cdb06bbe589b83145a993dca58090742cdc2d6681a'}, 'reviewer_2_fma_None': {'request': '82e55e1884806d9d9f3d85b940c8d2869a1fc9fd8941add0e1edcfa0da38163a', 'response': '0d56d540fa114a2c311ecb71a18a427df0bb7421a7054e020c84eee85d4ef537'}, 'reviewer_2_fma_0.0': {'request': 'a6e610a8e34e8391b630d62bae47052f997c06d503466954e3442f97f0ee255a', 'response': 'bae9672fbf3435f4e8b79e4b5af9c9f8b06fdac60511f867401ad18a627cae03'}, 'reviewer_2_fma_10.0': {'request': 'cf8c3160ea6b93c99a97201899f4a8d2d6d85a0dfdbce6fbfd79d353f5aa9026', 'response': '042a2efc23e8565580c94f5b37b32b624a5792ed521ef8ead319e5c98ea536da'}, 'pair_fma_None': {'request': '3b1ab443f1751db9a249e70dfc701b929ef2e2369d4704b0b6824d1d86e46987', 'response': 'd006fa05e4b76b94e2bc990e1f1708397e07b344e128174ac7dc0f946126683e'}, 'pair_fma_0.0': {'request': 'c3567170e834a1101933239204d6591bca888b1fbb0a45fcb63ad2431250e3e9', 'response': 'dad2b2086e2da89e3401d6e095c9e6f54f7b98490757a38ff4a2ac898a0274c5'}, 'pair_fma_10.0': {'request': '75c3f6687177f760bc347fdea6eff6ebf90ee9e43027c4cd289702f488968333', 'response': '5823f1a818ba46ad6cba624b1de9925cfcf74ce4e24acd4164539919ae8e14f4'}, 'helical_fma_None': {'request': '0441d04ab61d8b1614850e2a5fe92f418808c37a025ad44ccbe2dcd7bc189993', 'response': '810d0ed22ba837b0e39a02f040abc1bbfc01c33384e1c9ecfcf015a8fd30d352'}, 'helical_fma_0.0': {'request': '2404caf47a3a4999bb6c283e13fae91ba185da1ca0d8a9aeadff4494a5d7ef57', 'response': '1dcef8efd9142d2e3309c58adbab7d78d4ede838dec661db8b00b5ef352a7ee9'}, 'helical_fma_10.0': {'request': 'b8c8814332223107718399471a62de50570fe1f815064443dfd52f057e90a648', 'response': 'c4c3d618cb40f3132f165934e4a86bf15073ce5e63376f95b3b87d6c86234f22'}, 'internal_fma_None': {'request': '21d2548c3de106979a55424a8b5d8be313b098fa4f162e962f0b680293622073', 'response': '122c20e83693c16ab5caf39f3eb7630bbfb6c948b64dfa41c2e8d6e92758bc37'}, 'internal_fma_0.0': {'request': 'b23fa22e56bd5e3cb6e9004be5c9553cac7e1be393ec04c88f552bfa3f6bd23f', 'response': 'bb99cfe08cc52e840044fd9339c14c4499149fd7a3531f695b4f614bdb377f9f'}, 'internal_fma_10.0': {'request': '398f85fb65bbe155cf3a1e31990ca024fca49549d6dba0cbd3d1a19a36a33f2a', 'response': 'e03afd52fa22b95bc0a416ef01f128b3b64772a211dccd652b77d6a14a7e9829'}, 'planetary_fma_None': {'request': '5b1b10c802d7b46f2927ebe96867ede71e178236e5b29f8115be36fd2fea1fea', 'response': 'f213a231ac4a66c12533eed5f5e2d9101fc75d40cedff4731571245a11bc4318'}, 'planetary_fma_0.0': {'request': '1a595640a9eeadd13330687050502818ffcffe52bdd933549d345fc218d7c38a', 'response': '6bde9f32b5acf09635eb88ef2c90d9ae27775c09ec47393d0b30b34d8b76ac71'}, 'planetary_fma_10.0': {'request': '852bc8b965506c01c528a403e0fa0d4f76a61216bcf9242401b6684130773c45', 'response': 'dfbbbd8c7df90e127111a5ac9b63537283651ff349126dac1e1e87493eee91f5'}, 'compound_fma_None': {'request': '39e4d4fe67f21a926887adef1b61372909fae4bea42aea04dc416e9ed14a9e0d', 'response': '1919bd9360f6ba22d1a2a0f66423f965cc9922236e6024bf533df713de61d4a2'}, 'compound_fma_0.0': {'request': 'bd6323a0b845c998ecb8a12844a33714a2ed9fcd4d6e30b1052fb666050d5f0f', 'response': '71e605bbd830c5f578acd50848c56fe9c466f65dceae4a2766598b8f5fa53748'}, 'compound_fma_10.0': {'request': '62f5f1a456904e39c76f81ad5bc18a1de234177eb38b9b3eb9e1a4a5ce856ebd', 'response': '7558e9a1ba50b5cb48b4693a03f2cac6b65dbf891b8c88523449a925cb8d613c'}, 'robot930_fma_None': {'request': '89a75c1c45cc362a2a8f860d3239caecb043cbcc6e132d9ddc86b787a7cdda5d', 'response': 'b05fab861e6e75952708a00b1adf789c00faf24e6543836bdefd9e9b946082cf'}, 'robot930_fma_0.0': {'request': 'de1dcb500d9b6100f78fbae2e4c44992a8dc679fc3933004b3bba622b129f64f', 'response': '60c38c7296049cb7b67e9131f36e722af183637cd63a6a87f407b732a39c9c9b'}, 'robot930_fma_1.0': {'request': '6a1f56dc3acf5be7a02ee1c0d627e0d61668ba93ca0c84763d79aabc76e09e65', 'response': 'ce794290f71f15006a49974e25f11ecced0e3fc68005a093ca511e506bc3131b'}, 'robot930_fma_10.0': {'request': 'c336f7437925dea60994d19c4cd8755037c24e1f435ef9970c4cee83e88ad07f', 'response': '906182dc202bac0e22747c40a42aef691eae26a3fe84753200a0db454868a6ad'}}


@pytest.mark.parametrize("name,req", list(fsh_absent_cases()))
def test_absent_fsh_preserves_complete_v1_records(name, req):
    assert digest(req.to_dict()) == FSH_ABSENT_GOLDENS[name]["request"]
    result = req.execute()
    assert digest(settled(result.to_dict())) == FSH_ABSENT_GOLDENS[name]["response"]
    assert GearboxResponse.from_dict(result.to_dict()).to_dict() == result.to_dict()


INPUTS = [("pair", "f_sh_um", "main_mesh"),
          ("planetary", "sun_planet_f_sh_um", "sun_planet"),
          ("planetary", "planet_ring_f_sh_um", "planet_ring")]


@pytest.mark.parametrize("kind,field,mesh", INPUTS)
@pytest.mark.parametrize("bad", [-1., math.nan, math.inf, -math.inf, True, "0.1", []])
def test_fsh_input_validation_and_strict_decoder_path(kind, field, mesh, bad):
    stage = stage_for(kind)
    with pytest.raises(ValueError):
        replace(stage, **{field: bad})
    payload = GearboxRequest([replace(stage, **{field: .1})]).to_dict()
    payload["stages"][0][field] = bad
    with pytest.raises(FieldValidationError) as exc:
        GearboxRequest.from_dict(payload)
    assert exc.value.path == "/stages/0/"+field


@pytest.mark.parametrize("kind,field,mesh", INPUTS)
@pytest.mark.parametrize("value", [0., .1, 1.])
def test_fsh_v1_value_availability_and_provenance(kind, field, mesh, value):
    request = GearboxRequest([replace(stage_for(kind), **{field: value})])
    payload = request.to_dict()
    assert payload["stages"][0]["metric_availability"]["/"+field]["status"] == "available"
    assert GearboxRequest.from_dict(payload).to_dict() == payload
    result = request.execute()
    lf = result.result.stage_results[0].pair_ratings[mesh].load_factors
    assert lf.f_sh_um == value and lf.f_sh_source == "supplied"
    assert lf.to_dict()["f_sh_um"] == value
    assert lf.to_dict()["metric_availability"]["/f_sh_um"]["state"] == "estimated"
    assert "simplified:placeholder_shaft_bending_f_sh" not in lf.flags
    assert lf.f_ma_source == "estimated" and lf.state == "estimated"
    assert "misalignment_f_ma_estimated_rigid_carrier_caveat" in lf.flags
    assert GearboxResponse.from_dict(result.to_dict()).to_dict() == result.to_dict()
    payload["stages"][0]["metric_availability"]["/"+field]["status"] = "unavailable"
    with pytest.raises(FieldValidationError):
        GearboxRequest.from_dict(payload)


def test_legacy_estimated_fsh_diagnostic_is_not_invented_on_decode():
    lf = GearboxRequest([stage_for("pair")]).execute().result.stage_results[0].pair_ratings["main_mesh"].load_factors
    assert lf.f_sh_source == "estimated" and lf.f_sh_um > 0.
    encoded = lf.to_dict()
    assert "f_sh_um" not in encoded and "f_sh_source" not in encoded
    assert "/f_sh_um" not in encoded["metric_availability"]
    decoded = type(lf).from_dict(encoded)
    assert decoded.f_sh_um is None and decoded.f_sh_source == "estimated"
    assert decoded.to_dict() == encoded


@pytest.mark.parametrize("supplied", [False, True])
@pytest.mark.parametrize("mutation", ["source", "flag", "value"])
def test_decoder_rejects_inconsistent_fsh_provenance(supplied, mutation):
    request = GearboxRequest([replace(stage_for("pair"), f_sh_um=.1 if supplied else None)])
    payload = request.execute().to_dict()
    lf = payload["result"]["stage_results"][0]["pair_ratings"]["main_mesh"]["load_factors"]
    if mutation == "source":
        if supplied:
            del lf["f_sh_source"]
        else:
            lf["f_sh_source"] = "supplied"
    elif mutation == "flag":
        token = "simplified:placeholder_shaft_bending_f_sh"
        if supplied:
            lf["flags"].append(token)
        else:
            lf["flags"].remove(token)
    elif supplied:
        del lf["f_sh_um"]
    else:
        lf["f_sh_um"] = .1  # noncanonical injection into old estimated record
    with pytest.raises(FieldValidationError):
        GearboxResponse.from_dict(payload)


@pytest.mark.parametrize("compound", [False, True])
@pytest.mark.parametrize("field,mesh,other", [
    ("sun_planet_f_sh_um", "sun_planet", "planet_ring"),
    ("planet_ring_f_sh_um", "planet_ring", "sun_planet")])
@pytest.mark.parametrize("operation", ["point", "spectrum"])
def test_fsh_per_mesh_propagates_independently(compound, field, mesh, other, operation):
    stage = (PlanetaryStageSpec("compound", gear(20), gear(30), gear(70, is_internal=True),
        planet2=gear(20), stage_id="stage") if compound else stage_for("planetary"))
    spectrum = DutySpectrum([DutyBin(4., 100., 1.)], peak_torque_out_Nm=8.,
        peak_events=2, peak_speed_out_rpm=100.) if operation == "spectrum" else None
    req = GearboxRequest([stage], operation=operation, spectrum=spectrum)
    before = req.execute().result.stage_results[0].pair_ratings
    after = replace(req, stages=[replace(stage, **{field: 0.})]).execute().result.stage_results[0].pair_ratings
    assert after[other].to_dict() == before[other].to_dict()
    assert after[mesh].load_factors.f_sh_source == "supplied"
    assert after[mesh].load_factors.f_sh_um == 0.
    assert after[mesh].load_factors.K_Hbeta < before[mesh].load_factors.K_Hbeta


@pytest.mark.parametrize("supplied", [0., .1, 1., 10., 100.])
def test_fsh_method_c_independent_hand_oracle(supplied):
    # Spur z20/40, m2, b16, T1=12 Nm, standstill: Ft=2*12000/40=600 N;
    # Fm/b=600/16=37.5 N/mm; KA=Kgamma=Kv=1; supply f_ma=0.
    # Fbx=1.33*f_sh; Fby=Fbx-min(.15*Fbx,6); ratio=Fby*c_beta/75.
    # 0/.1/1 um full contact, 10/100 partial; 100 reaches the 6 um run-in cap.
    a = GearSpec(20, 2., 16., tooth_thickness_allowance_mm=.03)
    b = GearSpec(40, 2., 16., tooth_thickness_allowance_mm=.03)
    pg = analyze_pair(a, b)
    mf = compute_mesh_forces(mesh_name="oracle", pair_geom=pg,
                            total_torque_gear1_Nm=12., gear1_rel_speed_rpm=0.)
    lf = compute_iso6336_load_factors(pair_geom=pg, mesh_forces=mf,
        gear1_spec=a, gear2_spec=b, n1_rel_rpm=0., f_ma_um=0., f_sh_um=supplied)
    alpha = math.radians(20.)
    epsilon = (math.sqrt(22.**2-(20.*math.cos(alpha))**2)
        + math.sqrt(42.**2-(40.*math.cos(alpha))**2)-60.*math.sin(alpha))/(2.*math.pi*math.cos(alpha))
    c_prime = .8*.975*.375**.25/(.04723+.15551/20.+.25791/40.)  # rack dedendum 1.25, 37.5 of 100 N/mm
    c_beta = .85*c_prime*(.75*epsilon+.25)
    fbx = 1.33*supplied
    ratio = (fbx-min(.15*fbx, 6.))*c_beta/75.
    expected = 1.+ratio if ratio <= 1. else 2.*math.sqrt(ratio)
    nf = (16./4.5)**2/(1.+16./4.5+(16./4.5)**2)
    assert lf.K_Hbeta == pytest.approx(expected, rel=1e-12)
    assert lf.K_Fbeta == pytest.approx(expected**nf, rel=1e-12)
    assert lf.K_v == 1.
    assert (ratio <= 1.) == (supplied <= 1.)


@pytest.mark.parametrize("bad", [-1., math.nan, math.inf, -math.inf, True, "0.1", []])
def test_low_level_fsh_validation(bad):
    a, b = gear(20), gear(40)
    pg = analyze_pair(a, b)
    mf = compute_mesh_forces(mesh_name="m", pair_geom=pg, total_torque_gear1_Nm=1., gear1_rel_speed_rpm=0.)
    with pytest.raises(ValueError):
        compute_iso6336_load_factors(pair_geom=pg, mesh_forces=mf,
            gear1_spec=a, gear2_spec=b, n1_rel_rpm=0., f_sh_um=bad)


@pytest.mark.parametrize("kind", ["pair", "planetary"])
def test_all_duty_and_peak_evaluations_receive_fsh(kind, monkeypatch):
    import motor_ai_sim.gears.gearbox as gearbox_module
    original = gearbox_module.rate_pair_iso6336
    calls = []

    def record(**kwargs):
        calls.append((kwargs["f_sh_um"], kwargs["mesh_forces"].F_t_N))
        return original(**kwargs)

    monkeypatch.setattr(gearbox_module, "rate_pair_iso6336", record)
    stage = stage_for(kind)
    fields = ({"f_sh_um": .11} if kind == "pair" else
              {"sun_planet_f_sh_um": .11, "planet_ring_f_sh_um": .11})
    spectrum = DutySpectrum([DutyBin(4., 100., 1.), DutyBin(6., 200., 1.)],
                           peak_torque_out_Nm=8., peak_events=2, peak_speed_out_rpm=100.)
    response = GearboxRequest([replace(stage, **fields)], operation="spectrum", spectrum=spectrum).execute()
    assert response.result.peak_member_ratings
    assert len({force for _, force in calls}) >= 3
    assert all(value == .11 for value, _ in calls)


def robot_request(fsh=None):
    g = lambda z, **kw: GearSpec(z, .6, 10.5, tooth_thickness_allowance_mm=.02, **kw)
    stage = PlanetaryStageSpec("robot", g(20), g(40), g(100, is_internal=True),
        stage_id="robot", sun_planet_f_sh_um=fsh, planet_ring_f_sh_um=fsh)
    return GearboxRequest([stage], input_speed_rpm=600., torque_Nm=40., torque_at="output",
        lubricant="ROBOT_GREASE_NLGI1_PAO", request_id="fsh_robot_sensitivity")


def test_robot_fsh_sensitivity_remains_estimated():
    baseline = robot_request().execute().result.stage_results[0]
    for fsh in (.1, .11, 1.):
        result = robot_request(fsh).execute().result.stage_results[0]
        for mesh in ("sun_planet", "planet_ring"):
            before, after = baseline.pair_ratings[mesh], result.pair_ratings[mesh]
            lf = after.load_factors
            assert lf.f_sh_um == fsh
            assert lf.f_ma_um > 1.33*fsh  # manufacturing/assembly now dominates Fbx
            less = fsh < before.load_factors.f_sh_um
            assert (lf.K_Hbeta < before.load_factors.K_Hbeta) == less
            assert (after.min_S_H > before.min_S_H) == less
            assert lf.state == "estimated"
        assert result.pair_ratings["planet_ring"].gear2_rating.bending_state == "unsupported"
