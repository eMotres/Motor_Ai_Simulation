"""MCP Stage 1 tools — read-only views for external AI agents.

Pure functions over the stores the web already reads; the MCP transport and
auth live in ``mcp_app``.  Every function takes the caller's ``Principal`` and
runs inside :func:`acting_as`, which makes every in-process permission check
(``motor_access.catalog_access``, ``routes.family._require_die_access``, the
per-user workspace) answer exactly as the owner's own web session would.

PUBLIC-DATASHEET RULE: a machine is described by what a datasheet prints —
ratings, efficiency, loss split, temperatures, outer diameter, active length,
mass, slot/pole count, materials by name.  NEVER stator/rotor dimensions,
winding geometry, thumbnails or build signatures.  Every machine payload is
built from an explicit whitelist, and ``assert_no_geometry`` re-checks the
result against ``GEOMETRY_DENYLIST`` before it leaves the server.

NO-PRICE RULE (owner 2026-11-02): no price or quote talk with a customer before
the quote stage, and never through the MCP.  ``assert_no_commercial`` refuses any
answer carrying a cost, price, margin, markup, quote or currency field
(``COMMERCIAL_DENYLIST`` / ``COMMERCIAL_TOKENS``); ``mcp_app`` runs it on EVERY
tool answer, public tools included.

PUBLIC-CATALOG RULE (2026-10-19): the MCP is public-facing for every caller,
admins included.  Catalogue text is sanitised (``public_text``): no warehouse
stock (batches, lots, kilograms), no internal design notes or attributions, no
measurement-document paths.  Machines without a catalogue card (``card_date``)
are not listed - the same rule as the web's Motors tab for clients.
"""
from __future__ import annotations

import math
from contextlib import ExitStack, contextmanager
from typing import Any, Dict, Iterator, List, Optional

from motor_ai_sim.agent_keys import Principal
from motor_ai_sim.duty_kind import is_test_duty
from motor_ai_sim.public_text import public_strings, public_text, public_wire_spec

CATALOG_KINDS = ("magnets", "steels", "wires", "bearings", "devices", "dies")

#: Keys that must never appear anywhere in a tool answer (die geometry, winding
#: build, drawings, internal signatures, material curves).
GEOMETRY_DENYLIST = frozenset({
    "geometry", "geometry_overrides", "thumb_svg", "package_svg", "svg",
    "build_sig", "assignment_sig", "geometry_fingerprint",
    "slot_height", "core_thickness", "air_gap", "tooth_width", "tooth2_width",
    "cut_width", "insulation_thickness", "wire_width", "wire_height",
    "wire_width_mm", "wire_height_mm", "wire_spacing_x", "wire_spacing_y",
    "num_wires_per_slot", "turns", "wire_split", "slot_hs", "magnet_height",
    "rotor_house_height", "shaft_height", "magnet_fill_down", "magnet_fill_up",
    "magnet_fill_radius", "magnet_up_gap", "rotor_hole", "magnet_down_height",
    "magnet_lamination", "stator_fillet_r", "stator_fillet_r1", "rotor_fill_r",
    "stator_outer_notches", "magnet_flat", "magnet_pocket_clearance",
    "magnet_width", "magnet_chamfer", "pocket_corner_r", "pocket_follows_chamfer",
    "magnet_heel", "magnet_chamfer_bottom", "rotor_rib_root_fillet_r",
    "stator_inner_radius", "rotor_outer_radius", "rotor_inner_radius",
    "slot_width", "shaft_diameter", "slot_pitch", "pole_pitch", "angle_slot",
    "angle_pole", "daxis_deg", "bh_curve", "core_loss_curves", "payload",
    "payload_file", "gamma_deg", "file", "dir",
    # the CAD-measured bearing basis (re-audit R1, 2026-10-20): never on the MCP
    "thermal_path", "shaft_segments_mm", "segments_mm", "arm_segments_mm",
    "contact_core_mm2", "film_area_mm2", "char_len_mm",
    "rotor_face_open_fraction", "holder_open_fraction",
    "rotor_face_clearance_mm", "rotor_hub", "face_mm2", "mouth_mm2",
    "holder_open_fraction_ends", "rotor_face_mm2", "holder_face_mm2", "rim_face_mm2",
    "winding_mm2", "areas_mm2",
    "shaft_joints_mm2", "inner_clearance_mm", "outer_clearance_mm",
})


#: Keys that must never appear anywhere in a tool answer: money (owner 2026-11-02, the NO-PRICE RULE above).  Exact
#: names first; ``COMMERCIAL_TOKENS`` then catches any key with one of these words between underscores
#: (``unit_price``, ``order_cost_total``, ``quote_id`` ...).  ``margin`` is matched EXACTLY only: the physics margins
#: (``torque_margin_pct`` in check_fit, a mode's frequency margin) are engineering data, not our commercial margin.
COMMERCIAL_DENYLIST = frozenset({
    "margin", "margin_pct", "share_costs_with_oem", "by_currency", "mixed_currency",
    # the cost estimate's exchange rates and display-currency totals (``display_currency`` is caught by "currency")
    "fx", "fx_status", "rates", "converted",
    # the cost estimate's DHL quote table and shipping margin (``price`` / ``quoted_on`` inside are caught by the tokens)
    "dhl_lanes", "ship_margin_pct", "ship_round_eur", "ship_parcels", "ship_box_cm", "ship_service", "next_unit",
    # the customer's shared quote (owner 2026-11-03): its flag, mark, payment terms and display rates never leave
    # through the MCP either (``price`` / ``quote`` / ``payment`` are also caught by the tokens)
    "payment_terms", "quote_shared", "shared_quote", "exchange_rates", "per_eur", "total_price",
})
COMMERCIAL_TOKENS = frozenset({
    "price", "prices", "pricing", "priced", "cost", "costs", "costing", "markup", "quote", "quotes", "quoted",
    "quotation", "currency", "currencies", "subtotal", "invoice", "payment", "contingency", "exchange", "ecb",
})


def commercial_key(key: Any) -> bool:
    k = str(key).strip().lower()
    return k in COMMERCIAL_DENYLIST or any(t in COMMERCIAL_TOKENS for t in k.replace("-", "_").split("_"))


def assert_no_commercial(obj: Any, path: str = "$") -> None:
    """Raise if any key of `obj` (recursively) is a cost / price / margin / quote field."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if commercial_key(k):
                raise AssertionError(f"commercial field leaked: {path}.{k}")
            assert_no_commercial(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            assert_no_commercial(v, f"{path}[{i}]")


def no_commercial(obj: Any) -> Any:
    """``obj`` itself once it is checked - the guard ``mcp_app`` wraps every tool answer in."""
    assert_no_commercial(obj)
    return obj


class ToolError(ValueError):
    """A caller mistake (unknown kind/id, not visible) — reported to the agent."""


# ── identity ─────────────────────────────────────────────────────────────────

@contextmanager
def acting_as(principal: Principal) -> Iterator[None]:
    from motor_ai_sim import auth as _auth
    from motor_ai_sim import workspace as _ws
    user = _auth.agent_user_for(principal.email)
    if user is None:
        raise ToolError("account disabled")
    from motor_ai_sim import agent_actions as _aa
    with ExitStack() as st:
        st.enter_context(_auth.use_agent_user(user))
        st.enter_context(_aa.use_principal(principal))          # who the agent is: its name, credential and scopes (agent_actions)
        ident = _auth.caller_identity(None)
        if _ws.workspaces_root() is not None:
            who = str(ident.get("id") or "")
            ws = (_ws.process_workspace()
                  if who in (_auth.ANON_OWNER, _auth.ADMIN_OWNER, "")
                  else _ws.workspace_for_identity(who))
            st.enter_context(_ws.use_workspace(ws))
        st.enter_context(_ws.use_caller(ident))
        yield


# ── helpers ──────────────────────────────────────────────────────────────────

def _f(v: Any, nd: int = 3) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return round(x, nd)


def _match(q: Optional[str], *texts: Any) -> bool:
    if not q:
        return True
    ql = q.strip().lower()
    return any(ql in str(t or "").lower() for t in texts)


def assert_no_geometry(obj: Any, path: str = "$") -> None:
    """Raise if any key of `obj` (recursively) is on the denylist."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k) in GEOMETRY_DENYLIST:
                raise AssertionError(f"geometry field leaked: {path}.{k}")
            assert_no_geometry(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            assert_no_geometry(v, f"{path}[{i}]")


def _checked(obj: Any) -> Any:
    assert_no_geometry(obj)
    assert_no_commercial(obj)
    return obj


# ── catalog: materials, wires, bearings, devices ────────────────────────────

_MAGNET_KEYS = {"grade": "grade", "description": "description",
                "Br": "br_t", "Hc": "hc_a_per_m", "mu_rec": "mu_rec",
                "temperature_c": "card_temperature_c",
                "max_working_temp_c": "max_working_temp_c",
                "alpha_br_pct_per_k": "alpha_br_pct_per_k",
                "beta_hcj_pct_per_k": "beta_hcj_pct_per_k",
                "density": "density_kg_m3", "sigma": "conductivity_s_per_m",
                "tensile_strength_mpa": "tensile_strength_mpa",
                "thermal_conductivity": "thermal_conductivity_w_mk"}
_STEEL_KEYS = {"description": "description", "form": "form",
               "density": "density_kg_m3", "sigma": "conductivity_s_per_m",
               "stacking_factor": "stacking_factor",
               "thickness_mm": "lamination_thickness_mm",
               "yield_strength_mpa": "yield_strength_mpa",
               "youngs_modulus_gpa": "youngs_modulus_gpa",
               "core_loss_model": "core_loss_model",
               "thermal_conductivity": "thermal_conductivity_w_mk"}


def _materials(category: str) -> Dict[str, dict]:
    from motor_ai_sim import materials as _m
    lib = _m._load() or {}
    builtin = {c: dict(v or {}) for c, v in lib.items() if isinstance(v, dict)}
    try:
        from motor_ai_sim import materials_store as _ms
        merged = _ms.merge_library(builtin)
    except Exception:                                   # noqa: BLE001
        merged = builtin
    return {n: (d or {}) for n, d in (merged.get(category) or {}).items()
            if not (d or {}).get("hidden")}


def _mat_row(name: str, raw: dict, keymap: Dict[str, str]) -> dict:
    row: Dict[str, Any] = {"id": name}
    for src, dst in keymap.items():
        v = raw.get(src)
        if v is None:
            continue
        row[dst] = public_text(v) if isinstance(v, str) else _f(v, 6)
    row["provenance"] = {"source": "eMotres materials library",
                         "has_bh_curve": bool(raw.get("bh_curve")),
                         "has_core_loss_curves": bool(raw.get("core_loss_curves"))}
    return row


def _wires() -> List[dict]:
    import yaml
    from motor_ai_sim import workspace as _ws
    p = _ws.shared_root() / "wire_stock.yaml"
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:                                   # noqa: BLE001
        doc = {}
    out = []
    for w in doc.get("wires") or []:
        # Technical designation only: the stock table's spec text may carry
        # batches / lots / kilograms, and its provenance is the warehouse.
        out.append({"id": str(w.get("code")),
                    "spec": public_wire_spec(w.get("spec"), _f(w.get("thickness_mm")),
                                             _f(w.get("width_mm"))),
                    "thickness_mm": _f(w.get("thickness_mm")),
                    "width_mm": _f(w.get("width_mm")),
                    "insulation": w.get("insulation"),
                    "self_bonding": bool(w.get("self_bonding")),
                    "in_stock": bool((w.get("stock_kg") or 0) > 0),
                    "provenance": {"source": "eMotres wire catalog"}})
    return out


_BEARING_KEYS = ("description", "type", "d", "D", "B", "contact_angle_deg",
                 "balls", "seals", "default_lubricant", "n_limit_grease_rpm",
                 "n_limit_oil_air_rpm", "C_kn", "C0_kn")
_BEARING_RENAME = {"d": "bore_mm", "D": "outer_diameter_mm", "B": "width_mm",
                   "C_kn": "dynamic_load_rating_kn", "C0_kn": "static_load_rating_kn"}


def _bearings() -> List[dict]:
    from motor_ai_sim import bearings as _b
    lib = _b.library()
    out = []
    for n, card in (lib.get("bearings") or {}).items():
        row: Dict[str, Any] = {"id": n}
        for k in _BEARING_KEYS:
            if card.get(k) is not None:
                v = card.get(k)
                row[_BEARING_RENAME.get(k, k)] = public_text(v) if isinstance(v, str) else v
        # The card's free-text `note` is design commentary about our own
        # machines and measurements: never part of the public answer.
        row["provenance"] = {"source": lib.get("source")}
        out.append(row)
    return out


_DEVICE_KEYS = ("manufacturer", "family", "technology", "package",
                "package_common_name", "cooling", "v_dss_V", "i_d_100c_A",
                "i_d_25c_A", "t_j_max_c", "r_ds_on_25c_mohm",
                "r_ds_on_175c_mohm", "r_th_jc_k_w")


def _devices() -> List[dict]:
    from motor_ai_sim.inverter import devices as _d
    out = []
    for r in _d.list_devices():
        row: Dict[str, Any] = {"id": r.get("part")}
        for k in _DEVICE_KEYS:
            if r.get(k) is not None:
                row[k] = r.get(k)
        prov: Dict[str, Any] = {}
        try:
            p = _d.get_device(str(r.get("part"))).provenance() or {}
            prov = {k: p.get(k) for k in ("datasheet", "datasheet_revision")
                    if p.get(k)}
        except Exception:                               # noqa: BLE001
            pass
        spice = r.get("spice") if isinstance(r.get("spice"), dict) else {}
        prov["spice_model_status"] = spice.get("model_status")
        row["provenance"] = prov
        out.append(row)
    return out


def _visible_tree() -> List[dict]:
    """The caller's catalog tree - the SAME function the web's Motors tab calls,
    minus every configuration without a catalogue card (``card_date``) and every
    die left with none: uncomputed machines are not shown to clients (the rule of
    ``web/src/components/catalog/MotorsCatalog.tsx``)."""
    from fastapi import Response
    from motor_ai_sim.construction_privacy import public_bearings
    from motor_ai_sim.routes import family as _fam
    dies = list((_fam.tree(Response(), authorization=None) or {}).get("dies") or [])
    out = []
    for d in dies:
        # the MCP is public-facing for every caller (PUBLIC-CATALOG RULE): the
        # bearings' CAD basis never rides along, whoever the agent acts for
        cfgs = [({**c, "bearings": public_bearings(c["bearings"])}
                 if isinstance(c.get("bearings"), dict) else c)
                for c in d.get("configs") or [] if c.get("card_date")]
        if cfgs:
            out.append({**d, "configs": cfgs, "config_count": len(cfgs)})
    return out


def _ownership(die: dict, me: str) -> str:
    layer = die.get("layer")
    if layer is None or layer == "shared":
        return "catalog"
    if layer == "published":
        return "own_published" if die.get("owner") == me else "published"
    return "own"


def _dies_rows() -> List[dict]:
    rows = []
    for d in _visible_tree():
        rows.append({"id": d.get("name"),
                     "outer_diameter_mm": _f(d.get("stator_diameter")),
                     "slots": d.get("slots"), "poles": d.get("poles"),
                     "configurations": [c.get("name") for c in d.get("configs") or []],
                     "provenance": {"source": "eMotres die catalog",
                                    "layer": d.get("layer") or "catalog"}})
    return rows


def list_catalog(p: Principal, kind: str, query: Optional[str] = None) -> Dict[str, Any]:
    kind = (kind or "").strip().lower()
    if kind not in CATALOG_KINDS:
        raise ToolError(f"kind must be one of {list(CATALOG_KINDS)}")
    with acting_as(p):
        if kind == "magnets":
            rows = [_mat_row(n, r, _MAGNET_KEYS) for n, r in _materials("magnet").items()]
        elif kind == "steels":
            rows = [_mat_row(n, r, _STEEL_KEYS) for n, r in _materials("steel").items()]
        elif kind == "wires":
            rows = _wires()
        elif kind == "bearings":
            rows = _bearings()
        elif kind == "devices":
            rows = _devices()
        else:
            rows = _dies_rows()
    rows = [r for r in rows if _match(query, r.get("id"), r.get("description"),
                                      r.get("spec"), r.get("grade"),
                                      r.get("manufacturer"), r.get("family"),
                                      r.get("type"))]
    return _checked({"kind": kind, "count": len(rows), "entries": rows})


def get_catalog_entry(p: Principal, kind: str, id: str) -> Dict[str, Any]:
    res = list_catalog(p, kind)
    for r in res["entries"]:
        if str(r.get("id")) == str(id):
            return _checked({"kind": res["kind"], "entry": r})
    raise ToolError(f"no {res['kind']} entry '{id}' visible to this key")


# ── machines ─────────────────────────────────────────────────────────────────

def _battery_v(cfg: dict) -> Dict[str, Optional[float]]:
    b = cfg.get("battery") if isinstance(cfg.get("battery"), dict) else {}
    return {"dc_bus_nominal_v": _f(b.get("v_nom")), "dc_bus_min_v": _f(b.get("v_min")),
            "dc_bus_max_v": _f(b.get("v_max"))}


def _duty_headline(d: dict, k_now: Optional[float] = None) -> Dict[str, Any]:
    from motor_ai_sim import voltage_3d
    r = d.get("result") if isinstance(d.get("result"), dict) else {}
    vpk = voltage_3d.peak(d, k_now)
    return {"duty": d.get("name"), "mode": d.get("mode") or "motor",
            "speed_rpm": _f(d.get("rpm"), 1),
            "torque_nm": _f(d.get("torque_nm")), "power_kw": _f(d.get("power_kw")),
            "phase_current_a_rms": _f(d.get("current_arms")),
            "efficiency_pct": _f(r.get("efficiency_pct"), 2),
            # the 3-D corrected peak, corrected once (voltage_3d); "2d" = no 3-D factor is known for this machine
            "line_voltage_peak_v": _f(vpk["v"], 1), "line_voltage_basis": vpk["basis"],
            # THE motor mass is the FULL assembled mass (owner 2026-10-14); the active (EM parts) mass is the
            # separate row the electromagnetic model uses.  `mass_partial` = no CAD model yet: the active mass only.
            "mass_kg": _f(r.get("mass_kg")),
            "mass_active_kg": _f(r.get("mass_active_kg")),
            "mass_partial": bool(r.get("mass_partial", False)),
            "connection": d.get("star_delta") or None,
            # the shaft-power convention of the efficiency / power (1 = core loss on the shaft; 0 = an earlier run)
            "shaft_conv": 1 if (r.get("shaft_conv") == 1 or (d.get("summary") or {}).get("shaft_convention")
                                == "fe_on_shaft_k3d_v1") else 0,
            "saved_at": d.get("saved_at")}


def _machines() -> List[Dict[str, Any]]:
    from motor_ai_sim import auth as _auth
    me = str(_auth.caller_identity(None).get("id") or "")
    out = []
    for die in _visible_tree():
        for c in die.get("configs") or []:
            # bench-test / validation points are not offered to outside agents (owner 2026-10-28)
            from motor_ai_sim import voltage_3d
            _k = voltage_3d.config_k_flux_for(str(die.get("name") or ""), str(c.get("name") or ""))
            duties = [_duty_headline(d, _k) for d in c.get("duties") or [] if not is_test_duty(d)]
            masses = [x["mass_kg"] for x in duties if x["mass_kg"] is not None]
            out.append({
                "die": die.get("name"), "config": c.get("name"),
                "ownership": _ownership(die, me),
                "role": c.get("role"),
                "outer_diameter_mm": _f(die.get("stator_diameter")),
                "active_length_mm": _f(c.get("stack_mm")),
                "mass_kg": masses[0] if masses else None,
                "mass_active_kg": _f((c.get("mass") or {}).get("active_kg")),
                "mass_partial": bool((c.get("mass") or {}).get("partial", True)),
                "slots": die.get("slots"), "poles": die.get("poles"),
                "magnet": c.get("magnet"), "core_steel": c.get("steel"),
                **_battery_v(c),
                "duties": duties,
            })
    return out


def list_machines(p: Principal) -> Dict[str, Any]:
    with acting_as(p):
        ms = _machines()
    return _checked({"count": len(ms), "machines": ms,
                     "note": "headline numbers are saved simulation results; "
                             "call get_machine_performance for one duty"})


def _find_cooling(obj: Any, depth: int = 0) -> Optional[str]:
    if depth > 4:
        return None
    if isinstance(obj, dict):
        v = obj.get("cooling_mode")
        if isinstance(v, str) and v:
            return v
        for x in obj.values():
            r = _find_cooling(x, depth + 1)
            if r:
                return r
    return None


def _performance(die_name: str, cfg_name: str, duty_name: str) -> Dict[str, Any]:
    from motor_ai_sim import auth as _auth
    me = str(_auth.caller_identity(None).get("id") or "")
    die = next((d for d in _visible_tree() if d.get("name") == die_name), None)
    cfg = next((c for c in (die or {}).get("configs") or []
                if c.get("name") == cfg_name), None)
    duty = next((d for d in (cfg or {}).get("duties") or []
                 if d.get("name") == duty_name), None)
    if duty is None:
        # Same answer for "does not exist" and "not yours" — as the web's 404.
        raise ToolError(f"machine '{die_name} / {cfg_name} / {duty_name}' not found")
    r = duty.get("result") if isinstance(duty.get("result"), dict) else {}
    from motor_ai_sim import duty_results as _dr
    stored = ((_dr.index(die_name).get(cfg_name) or {}).get(duty_name) or {})
    coupled = stored.get("coupled") if isinstance(stored.get("coupled"), dict) else {}
    from motor_ai_sim import voltage_3d
    _k = voltage_3d.config_k_flux_for(die_name, cfg_name)
    head = _duty_headline(duty, _k)
    _kv = voltage_3d.kv(duty, _k)
    losses = {"total_electromagnetic_w": _f(r.get("loss_w"), 1),
              "core_w": _f(r.get("p_core_w"), 1),
              "copper_w": _f(r.get("p_stranded_w"), 1),
              "solid_parts_eddy_w": _f(r.get("p_solid_w"), 1),
              "mechanical_w": _f(r.get("loss_mech_w"), 1)}
    temps = {"coil_c": _f(coupled.get("coil_temp_c"), 1),
             "magnet_c": _f(coupled.get("magnet_temp_c"), 1),
             "magnet_max_c": _f(coupled.get("magnet_temp_max_c"), 1),
             "bearing_c": _f(coupled.get("bearing_temp_c"), 1),
             "thermally_converged": coupled.get("converged"),
             "cooling": _find_cooling(stored)}
    cr = duty.get("continuous_rating") or {}
    ttl = duty.get("time_to_limit") or {}
    ratings = {
        "continuous_current_a_rms": _f(cr.get("i_cont_A")),
        "continuous_torque_nm": _f(cr.get("torque_Nm")),
        "continuous_limiting_part": cr.get("part"),
        "continuous_cooling": cr.get("cooling_label"),
        "time_to_limit_from_cold_s": _f(ttl.get("cold_s"), 1),
        "time_to_limit_from_rated_s": _f(ttl.get("rated_s"), 1),
        "time_to_limit_part": ttl.get("part"),
        # 3-D corrected once (voltage_3d.kv); "2d" = no 3-D factor is known for this machine
        "kv_rpm_per_v": _f(_kv["v"], 2), "kv_basis": _kv["basis"],
        "kv_is_noload": _kv["noload"],
        "torque_ripple_pct": _f(r.get("ripple_pct"), 2),
        "current_density_a_mm2": _f(r.get("j_coil_a_mm2"), 2),
        "end_effect_3d_factor": _f(r.get("end3d_k"), 4),
    }
    return {
        "die": die_name, "config": cfg_name, "duty": duty_name,
        "ownership": _ownership(die, me),
        "outer_diameter_mm": _f(die.get("stator_diameter")),
        "active_length_mm": _f(cfg.get("stack_mm")),
        "slots": die.get("slots"), "poles": die.get("poles"),
        "magnet": cfg.get("magnet"), "core_steel": cfg.get("steel"),
        **_battery_v(cfg),
        "operating_point": head,
        "losses": losses, "temperatures": temps, "ratings": ratings,
        "duty_cycle": duty.get("duty_cycle") if isinstance(duty.get("duty_cycle"), dict) else None,
        "recorded_at": r.get("recorded_at"),
        "source": "saved simulation results (2-D FEM, energy torque); nothing "
                  "is solved by this call",
    }


def get_machine_performance(p: Principal, die: str, config: str, duty: str) -> Dict[str, Any]:
    with acting_as(p):
        out = _performance(die, config, duty)
    return _checked(out)


# ── check_fit ────────────────────────────────────────────────────────────────

def check_fit(p: Principal, torque_nm: float, speed_rpm: float,
              voltage_v: Optional[float] = None,
              max_diameter_mm: Optional[float] = None,
              max_length_mm: Optional[float] = None,
              max_mass_kg: Optional[float] = None,
              cooling: Optional[str] = None, limit: int = 10) -> Dict[str, Any]:
    if not (torque_nm and torque_nm > 0 and speed_rpm and speed_rpm > 0):
        raise ToolError("torque_nm and speed_rpm must be positive")
    with acting_as(p):
        ms = _machines()
        cool_of: Dict[tuple, Optional[str]] = {}
        from motor_ai_sim import duty_results as _dr
        for m in ms:
            idx = _dr.index(str(m["die"])).get(str(m["config"])) or {}
            for d in m["duties"]:
                cool_of[(m["die"], m["config"], d["duty"])] = _find_cooling(
                    idx.get(str(d["duty"])) or {})
    fits, rejected = [], []
    conv_of = {(m["die"], m["config"], d["duty"]): d.get("shaft_conv", 0) for m in ms for d in m["duties"]}
    for m in ms:
        for d in m["duties"]:
            reasons, unverified, margins = [], [], {}

            def _chk(name, have, need, *, at_least: bool):
                if need is None:
                    return
                if have is None:
                    unverified.append(f"{name}: not recorded")
                    return
                mg = (have - need) / need * 100.0 if at_least else (need - have) / need * 100.0
                margins[f"{name}_margin_pct"] = round(mg, 1)
                if mg < 0:
                    reasons.append(f"{name} {have:g} {'<' if at_least else '>'} {need:g}")

            _chk("torque_nm", d["torque_nm"], torque_nm, at_least=True)
            _chk("speed_rpm", d["speed_rpm"], speed_rpm, at_least=True)
            _chk("line_voltage_peak_v", d["line_voltage_peak_v"], voltage_v, at_least=False)
            _chk("outer_diameter_mm", m["outer_diameter_mm"], max_diameter_mm, at_least=False)
            _chk("active_length_mm", m["active_length_mm"], max_length_mm, at_least=False)
            _chk("mass_kg", d["mass_kg"] if d["mass_kg"] is not None else m["mass_kg"],
                 max_mass_kg, at_least=False)
            if cooling:
                have_c = cool_of.get((m["die"], m["config"], d["duty"]))
                if not have_c:
                    unverified.append("cooling: not recorded")
                elif cooling.strip().lower() not in have_c.lower():
                    reasons.append(f"cooling '{have_c}' != '{cooling}'")
            row = {"die": m["die"], "config": m["config"], "duty": d["duty"],
                   "ownership": m["ownership"], "mode": d["mode"],
                   "torque_nm": d["torque_nm"], "speed_rpm": d["speed_rpm"],
                   "power_kw": d["power_kw"], "efficiency_pct": d["efficiency_pct"],
                   "mass_kg": d["mass_kg"], "outer_diameter_mm": m["outer_diameter_mm"],
                   "active_length_mm": m["active_length_mm"], **margins}
            if reasons:
                rejected.append({**row, "reasons": reasons})
            else:
                fits.append({**row, "unverified": unverified})
    # two shaft-power conventions are never ranked together: a stored duty of an earlier run (every loss on the
    # electrical side) is flagged and sorts after the current convention's (owner 2026-11-25)
    # The basis is named on a marked row always and on an earlier row only when the answer lists both kinds: an
    # answer of earlier rows alone keeps its earlier shape.
    marked_of = {id(r): conv_of.get((r["die"], r["config"], r["duty"])) == 1 for r in fits + rejected}
    mixed = len(set(marked_of.values())) > 1
    for r in fits + rejected:
        if marked_of[id(r)]:
            r["shaft_convention"] = "core loss on the shaft"
        elif mixed:
            r["shaft_convention"] = "earlier run: every loss on the electrical side"
    fits.sort(key=lambda r: (not marked_of[id(r)], len(r["unverified"]),
                             r["mass_kg"] if r["mass_kg"] is not None else 1e9,
                             -(r["efficiency_pct"] or 0)))
    rejected.sort(key=lambda r: len(r["reasons"]))
    lim = max(1, min(int(limit or 10), 50))
    return _checked({
        "requirements": {"torque_nm": torque_nm, "speed_rpm": speed_rpm,
                         "voltage_v": voltage_v, "max_diameter_mm": max_diameter_mm,
                         "max_length_mm": max_length_mm, "max_mass_kg": max_mass_kg,
                         "cooling": cooling},
        "rule": ("a saved duty fits when it delivers >= torque at >= speed, its "
                 "peak line voltage <= voltage_v (DC bus), and OD / active length "
                 "/ mass are within the limits; ranked by fewest unverified "
                 "checks, then lightest, then most efficient"),
        "fits": fits[:lim], "fit_count": len(fits),
        "rejected": rejected[:lim], "rejected_count": len(rejected),
    })


#: The one rule about money and dates (owner 2026-10-26 / 2026-11-02).  Quoted
#: verbatim in the guide and the server instructions; tests check that no tool
#: description and no other line of the guide talks about it.
NO_PRICE_RULE = ("NO PRICES: this server never gives, estimates or discusses "
                 "prices, quotes, costs, budgets or lead times, and neither "
                 "does the agent. The order ends at a submitted specification; "
                 "MOTRES engineers run the full simulation and agree the design "
                 "with the customer first, and they contact the customer about "
                 "everything after that.")

def simulations_closed() -> bool:
    """Are simulations closed to clients right now?  Follows ``MOTRES_SOLVE_ADMIN_ONLY`` (auth.solve_admin_only), so the
    texts below, the ``simulate`` tool description and the capability rows reopen with the setting - no text edit."""
    from motor_ai_sim import auth as _auth
    return _auth.solve_admin_only()


#: What an agent reads about ``simulate`` while simulations are closed (owner 2026-11-04: MOTRES engineers run them; clients
#: view results and order).  No price, quote, cost or date.
SIM_CLOSED_NOTE = ("Simulations are run by MOTRES engineers for now. The simulate tool is listed, but it answers "
                   "status 'simulations_closed' with a user_message to relay, queues nothing and uses no daily-limit "
                   "slot: do not retry it.")

_GUIDE_HEAD = """# AeroStator MCP — how to use (Stages 1-3, orders, public discovery)

AeroStator (aerostator.com, by eMotres) designs permanent-magnet
motors/generators and keeps a catalog of simulated machines (2-D FEM,
energy-method torque, coupled thermal).

Hierarchy: a *die* (lamination) -> *configurations* (stack length, winding,
materials) -> *duties* (operating points with saved results).

Public tools (no sign-in; service description only, never user data):
- describe_service, list_capabilities, list_calculation_types
- get_input_requirements(calculation_type) — inputs with UCUM units and ranges
- how_to_authenticate — OAuth / API-key sign-in, scopes, sign-up URL
- start_sign_up — the sign-up page for a user without an account

Everything else needs sign-in.  A refused call answers HTTP 401 (403 for a
missing scope) with error.data = {error, required_action (sign_in | sign_up |
reauthenticate | grant_scope), required_scope, tool, sign_up_url,
authorize_url, resource_metadata_url, docs_url, user_message}: relay
user_message and let the user click Connect / Sign in in the AI app.  Never
ask for a password in chat.

Tools after sign-in:
- list_catalog(kind, query?) — magnets | steels | wires | bearings | devices | dies
- get_catalog_entry(kind, id)
- list_machines() — machines this key's owner may see, with headline ratings
- get_machine_performance(die, config, duty) — one duty's saved results
- check_fit(torque_nm, speed_rpm, ...) — ranked machines meeting requirements

"""

_GUIDE_STAGE3_OPEN = """Stage 3 (scopes designs:write + simulate) — design a motor for the engineer:
- start_design(requirements, base?, name?) — a DRAFT from the nearest existing
  machine, scaled by stack length / turns / parallel paths.  If the answer says
  status 'needs_input', ASK THE ENGINEER each listed field (why + options are
  written for him), then call again.  'no_fit' says which limit blocks it.
- simulate(design_id, what=em|thermal|coupled, steps?) -> job_id (queued on the
  user's own queue; daily fair-use limit)
- get_job(job_id) — state, position, progress, ETA, error
- get_design_result(design_id) — torque, power, shaft efficiency, losses,
  temperatures, limits, mass; requirement checks
- open_in_configure(design_id) — link for the engineer to tune it interactively

Example: "I need 12 N*m at 3000 rpm, 48 V" -> start_design -> needs_input
[cooling, duty] -> ask -> start_design again -> simulate(em) -> get_job until
done -> get_design_result -> open_in_configure link to the engineer.
"""

_GUIDE_STAGE3_CLOSED = """Stage 3 (scopes designs:write + simulate) — design a motor for the engineer:
- start_design(requirements, base?, name?) — a DRAFT from the nearest existing
  machine, scaled by stack length / turns / parallel paths.  If the answer says
  status 'needs_input', ASK THE ENGINEER each listed field (why + options are
  written for him), then call again.  'no_fit' says which limit blocks it.
- simulate(design_id, what=em|thermal|coupled, steps?) — CLOSED for now.  """ + SIM_CLOSED_NOTE + """
- get_job(job_id) — state, position, progress, ETA, error of a job that exists
- get_design_result(design_id) — the draft's analytical estimate and any finished
  run; requirement checks
- open_in_configure(design_id) — link for the engineer to tune it interactively

Example: "I need 12 N*m at 3000 rpm, 48 V" -> start_design -> needs_input
[cooling, duty] -> ask -> start_design again -> get_design_result ->
open_in_configure link to the engineer.  For the FEM simulation of the motor,
use the order flow below: it ends at a submitted specification and MOTRES
engineers run the simulation.
"""

_GUIDE_ORDERS = """
Order a motor (scopes projects:read + projects:write) — turn the customer's
requirements into a development project with a submitted specification:
1. get_spec_form(lang?) — the form, generated from the live schema: sections,
   field ids, labels, units, required flags, choices, which fields accept
   not_known_yet, the key point and mission phase rows, and how to fill it.
2. create_order(title, customer_org?, application?, answers?) — opens a
   project owned by the user (he is its owner and the only one who edits the
   specification) and saves the first answers.  Returns project_id, revision,
   link, completeness and needs_input.
3. update_spec(project_id, revision, answers) — merges answers into the draft.
   Ask the user for every needs_input row (label, unit and reason are written
   to be read out), never invent a value; mark a field 'not_known_yet' only
   when the user says so.  Numbers in the field's unit; one key point per
   continuous and per peak operating point.  Repeat until needs_input is empty.
4. submit_spec(project_id, revision) — creates the specification version;
   MOTRES engineers review it, run the full simulation and contact the user
   in the project's messages.
5. get_order_status(project_id?) — the user's own projects: stage, completeness,
   submitted version, linked motor names, unread messages.
Answers that come back 'agreement_required' or 'project_limit' carry a
user_message: relay it (the user accepts the platform agreement himself on
aerostator.com; an agent never accepts it).  Only the user's own projects are
visible; only the project owner changes the specification.

""" + NO_PRICE_RULE + """

Rules: read tools solve nothing; numbers are the last saved simulation.  Drafts
never change the user's saved machines or the machine he has open.
Units are in field names (_nm, _rpm, _kw, _v, _mm, _kg, _c, _pct).
Only public-datasheet data is returned — no internal dimensions or drawings.
"""


def guide() -> str:
    """The ``emotres://guide`` text.  The simulation block follows the setting (``simulations_closed``)."""
    stage3 = _GUIDE_STAGE3_CLOSED if simulations_closed() else _GUIDE_STAGE3_OPEN
    return _GUIDE_HEAD + stage3 + _GUIDE_ORDERS


def __getattr__(name: str):
    # ``GUIDE`` stays importable (tests, older callers) and always reads the setting at the time it is used.
    if name == "GUIDE":
        return guide()
    raise AttributeError(name)
