"""FastAPI server for motor geometry API.

Usage:
    uvicorn motor_ai_sim.api:app --reload --port 8000
    python -m motor_ai_sim.api
"""

import logging
import re
import threading
from pathlib import Path

# ── the solver's own log has to REACH the backend log ─────────────────────
# uvicorn configures its `uvicorn.*` loggers and leaves the root logger alone
# at WARNING, so everything this project logs at INFO — the torque method, the
# eddy-solve loss split, the loss map's volume-integral cross-check, why a
# field-view snapshot probe missed — was written and then dropped on the floor.
# Every one of those lines exists to be READ when a number looks wrong; a
# cross-check nobody can see is not a cross-check.
#
# skfem is pinned back to WARNING: it logs two INFO lines per assembly, which
# is thousands of lines per transient and would bury exactly what this is for.
if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("skfem").setLevel(logging.WARNING)

# ── Persistent rotating log ──────────────────────────────────────────────────
# logs/api.log, rotated at midnight, 3 days kept — enough for a post-mortem
# and never grows unbounded.  Born of a real failure (2026-08-23): a demag
# view produced a physically impossible map, the process that solved it was
# already restarted, and logs/api.log held six lines from a long-dead run —
# the defect could not be reconstructed.  The handler is attached to the ROOT
# logger so every module's INFO/WARNING lands in the file (uvicorn's own
# loggers propagate there too); the console keeps whatever basicConfig set up.
# Attached ONCE per process and only in the SERVER process — refine_proc eval
# subprocesses import modules directly (never this file), so there is no
# multi-process contention on the rotation.
# Data protection (audit 2026-09-29 #9): everything this process creates —
# identity stores, logs, workspace files, sqlite — is born 0600 / 0700.
import sys as _sys_umask
from motor_ai_sim.private_files import apply_process_umask as _apply_umask
if "pytest" not in _sys_umask.modules:      # the suite's tmp files stay as they were
    _apply_umask()


def _attach_file_log() -> None:
    import os as _os
    import sys as _sys
    from logging.handlers import TimedRotatingFileHandler
    # NOT under pytest: the suite imports this module too, and a second
    # process appending to (and rotating!) the same file garbles the very
    # post-mortem record this exists for.
    if "pytest" in _sys.modules or _os.environ.get("MOTOR_AI_NO_FILE_LOG"):
        return
    _dir = _os.path.join(_os.path.dirname(_os.path.dirname(
        _os.path.dirname(_os.path.abspath(__file__)))), "logs")
    try:
        _os.makedirs(_dir, exist_ok=True)
        _fh = TimedRotatingFileHandler(
            _os.path.join(_dir, "api.log"), when="midnight", backupCount=3,
            encoding="utf-8", delay=True)
        _fh.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"))
        _fh.setLevel(logging.INFO)
        _root = logging.getLogger()
        if not any(isinstance(h, TimedRotatingFileHandler) for h in _root.handlers):
            _root.addHandler(_fh)
        # uvicorn keeps its access/error loggers non-propagating with its own
        # console handlers; the post-mortem needs the REQUEST lines in the file
        # (yesterday's forensic question was literally "what did the demag view
        # get called with") — so let them propagate to the root file handler.
        for _ln in ("uvicorn.access", "uvicorn.error"):
            logging.getLogger(_ln).propagate = True
    except Exception as _e:   # noqa: BLE001 — a log-file problem must not kill the API
        logging.getLogger(__name__).warning("file log unavailable: %s", _e)


_attach_file_log()

# Logging hygiene (audit 2026-09-29): no bearer tokens / JWTs / agent keys /
# passwords, and no raw client IPs (keyed hash instead) in any log line.
from motor_ai_sim import log_redaction as _log_redaction
_log_redaction.install()

from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from typing import Optional

from pydantic import BaseModel

from motor_ai_sim.config import (get_config, get_material_assignments,
                                 clear_config_cache, edit_config_text,
                                 DEFAULT_CONFIG_PATH as _DEFAULT_CONFIG_PATH)
from motor_ai_sim.routes.geometry import router as geometry_router
from motor_ai_sim.routes.pipeline import router as pipeline_router
from motor_ai_sim.routes.simulation import router as simulation_router
from motor_ai_sim.routes.static3d import router as static3d_router
from motor_ai_sim.routes.field3d import router as field3d_router
from motor_ai_sim.routes.mechanical import router as mechanical_router
from motor_ai_sim.routes.panel_settings import router as panel_settings_router
from motor_ai_sim.routes.thermal import router as thermal_router
from motor_ai_sim.routes.flow import router as flow_router
from motor_ai_sim.routes.coupled import router as coupled_router
from motor_ai_sim.routes.controller import router as controller_router
from motor_ai_sim.routes.controller_catalog import router as controller_catalog_router
from motor_ai_sim.routes.bearings import router as bearings_router
from motor_ai_sim.routes.wire_stock import router as wire_stock_router
from motor_ai_sim.routes.propellers import router as propellers_router
from motor_ai_sim.routes.flight import router as flight_router
from motor_ai_sim.routes.structural import router as structural_router
from motor_ai_sim.routes.optimization import router as optimization_router
from motor_ai_sim.routes.optimization_runs import router as optimization_runs_router
from motor_ai_sim.routes.display_state import router as display_state_router
from motor_ai_sim.routes.overview import router as overview_router
from motor_ai_sim.routes.job_status import router as job_status_router
from motor_ai_sim.routes.production_lifecycle import router as production_lifecycle_router
from motor_ai_sim.routes.die_archive import router as die_archive_router
from motor_ai_sim.routes.designation import router as designation_router
from motor_ai_sim.routes.presets import router as presets_router
from motor_ai_sim.routes.catalog import router as catalog_router
from motor_ai_sim.routes.catalog_cards import router as catalog_cards_router
from motor_ai_sim.routes.saved_sims import router as saved_sims_router
from motor_ai_sim.routes.freecad import router as freecad_router
from motor_ai_sim.routes.cad_editor import router as cad_editor_router
from motor_ai_sim.routes.fusion import router as fusion_router
from motor_ai_sim.routes.family import router as family_router
from motor_ai_sim.routes.takes import router as takes_router
from motor_ai_sim.routes.motor_revisions import router as motor_revisions_router
from motor_ai_sim.routes.cogging import router as cogging_router
from motor_ai_sim.routes.motor_view import router as motor_view_router
# The PDF report export — same /api/family prefix and the same die gate as the
# datasheet route it sits beside, in its own module because it reads four other
# routers' last-result stores (see routes/report.py).
from motor_ai_sim.routes.report import router as report_router
from motor_ai_sim.routes.my_motors import router as my_motors_router
from motor_ai_sim.routes.auth_local import router as auth_local_router
from motor_ai_sim.routes.newsletter import router as newsletter_router, notices_router
from motor_ai_sim.routes.comm_prefs import router_me as comm_prefs_me_router, router_token as comm_prefs_token_router, router_admin as comm_prefs_admin_router
from motor_ai_sim.routes.sweep_config import router as sweep_config_router
from motor_ai_sim.routes.account import router as account_router
from motor_ai_sim.routes.account_data import router as account_data_router
from motor_ai_sim.routes.assistant_conversations import router as assistant_conversations_router
from motor_ai_sim.routes.admin import router as admin_router
from motor_ai_sim.routes.admin_analytics import router as admin_analytics_router
from motor_ai_sim.routes.admin_analytics_accounts import router as admin_analytics_accounts_router
from motor_ai_sim.routes.activity import router as activity_router, admin_router as activity_admin_router
from motor_ai_sim.routes.model3d import router as model3d_router
from motor_ai_sim.routes.construction import router as construction_router
from motor_ai_sim.routes.nda import router as nda_router
from motor_ai_sim.routes.legal import admin_router as legal_admin_router, router as legal_router
from motor_ai_sim.routes.platform_agreement import admin_router as agreement_admin_router, dataset_router as dataset_exclusions_router, router as agreement_router
from motor_ai_sim.routes.verification import router as verification_router, admin_router as verification_admin_router
from motor_ai_sim.routes.data_sharing import router as data_sharing_router
from motor_ai_sim.routes.cluster import router as cluster_router
from motor_ai_sim.routes.compute_nodes import (
    router as compute_nodes_router, admin_router as compute_nodes_admin_router)
from motor_ai_sim.routes.support import router as support_router
from motor_ai_sim.routes.public_motors import router as public_motors_router
from motor_ai_sim.routes.public_documents import router as public_documents_router
from motor_ai_sim.routes.modules import router as modules_router
from motor_ai_sim.routes.messages import router as messages_router
from motor_ai_sim.routes.system_graph import router as system_graph_router
from motor_ai_sim.routes.components import router as components_router
from motor_ai_sim.routes.kernel import router as kernel_router
from motor_ai_sim.routes.jobs_api import router as jobs_router
from motor_ai_sim.routes.history import router as history_router
from motor_ai_sim.routes.agent_keys import router as agent_keys_router, admin_router as admin_agent_keys_router
from motor_ai_sim.services.geometry_service import get_current_geometry, params_to_dict
from motor_ai_sim import materials as mat_lib
from motor_ai_sim.materials import UnknownMaterialError
from motor_ai_sim import materials_store
from motor_ai_sim.auth import require_admin

# Boot (migration Stage 6).  Two lines, both no-ops on this workstation:
# ``run_startup_checks`` refuses the boot only on a case-ambiguous catalog — a
# condition NTFS cannot even express — and warns about an implicit AUTH_SECRET
# or a missing report dependency; ``watchdog_notify`` does nothing at all
# unless systemd set NOTIFY_SOCKET.  See both modules for why.
from contextlib import asynccontextmanager as _asynccontextmanager
from motor_ai_sim.startup_checks import run_startup_checks as _run_startup_checks
from motor_ai_sim import watchdog_notify as _watchdog


@_asynccontextmanager
async def _lifespan(_app):
    _log_redaction.install()        # again: uvicorn may have (re)built its handlers
    _run_startup_checks()
    # New device cards of the image are copied into the live shared catalogue; never overwrites (seed_devices.py).
    from motor_ai_sim.seed_devices import seed_new_device_cards as _seed_new_device_cards
    _seed_new_device_cards()
    # Deploy stage 2 (docs/DEPLOY_STAGE2.md): which process is this?  Leader-only work runs in exactly one place - the
    # process that computes.  The API role (blue / green, two of them alive during a switch) never resumes a sweep.
    from motor_ai_sim import roles as _roles
    _log = logging.getLogger(__name__)
    _log.info("process role: %s (instance %s, build %s)", _roles.role(), _roles.instance() or "-",
              _roles.build_id() or "-")
    try:
        from motor_ai_sim.routes.optimization import cogging_identity_status as _cis
        _st = _cis(0.0)
        (_log.info if _st["ok"] else _log.error)(
            "cogging identity: %s", "can be formed" if _st["ok"] else "CANNOT be formed (%s): Cogging pp returns no value" % _st["reason"])
    except Exception as _e:                                 # noqa: BLE001
        _log.error("cogging identity check failed: %s", _e)
    if _roles.serves_compute():
        if _roles.is_worker():
            # Nothing can be running in a process that has just started: records left "queued"/"running" by a crash
            # would hold the next deploy's idle check for ever.
            try:
                from motor_ai_sim import jobs as _jobs_mod
                _n = _jobs_mod.recover_stale_records()
                if _n:
                    _log.warning("marked %d stale job record(s) interrupted at worker start", _n)
            except Exception as _e:
                _log.warning("stale job records not recovered: %s", _e)
        # Resume any incomplete sweeps from before the restart
        try:
            from motor_ai_sim import sweep_resume as _sweep_resume
            _sweep_resume.resume_incomplete_sweeps()
        except Exception as _e:
            _log.warning("sweep resumption failed: %s", _e)
    _watchdog.start()
    # Project motor grants follow the project (owner 2026-10-27): the candidates stored before that (the "21 motor grants may
    # need review") are settled once, idempotently; what fails the rule stays listed.  A no-op without candidates.
    if not _roles.is_worker():
        try:
            from motor_ai_sim.development import grant_cleanup as _grant_cleanup
            _gc = _grant_cleanup.drain_all()
            if _gc.get("removed") or _gc.get("left"):
                _log.info("project grant cleanup at start: %s", _gc)
        except Exception as _e:                          # noqa: BLE001
            _log.warning("project grant cleanup not run: %s", _e)
    # The stored Configure answers are built ahead of any request (owner 2026-10-19: "it must already be ready"):
    # a separate low-priority process, so its S1 searches never hold this process's GIL.  Off on a workstation.
    try:
        from motor_ai_sim import configure_warm as _cwarm
        if not _roles.is_worker():
            _cwarm.start_background()
    except Exception as _e:                              # noqa: BLE001
        _log.warning("configure warm-up not started: %s", _e)
    # MCP server for external AI agents (Stage 1, docs/MCP_2026-09-28.md): the
    # SDK's session manager lives for the whole process.  A missing `mcp`
    # package must not take the API down — /mcp then answers 404.
    from contextlib import AsyncExitStack as _AES
    async with _AES() as _stack:
        if _MCP_OK:
            try:
                from motor_ai_sim import mcp_app as _mcp_app
                await _stack.enter_async_context(_mcp_app.lifespan())
            except Exception as _e:                      # noqa: BLE001
                logging.getLogger(__name__).error("MCP server not started: %s", _e)
        try:
            yield
        finally:
            _watchdog.stop()


from fastapi import Depends as _Depends
from motor_ai_sim.motor_access import config_path_gate as _config_path_gate

app = FastAPI(
    title="Motor Geometry API",
    description="REST API for electric motor geometry parameters",
    version="0.1.0",
    lifespan=_lifespan,
    # A PRIVATE configuration is a 404 on every route that names it in the path
    # or the query (motor_access.config_path_gate) - the net under the per-route
    # gates, so a route added later cannot forget the rule.
    dependencies=[_Depends(_config_path_gate)],
)

import os as _os
_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://localhost:5174",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174",
    "http://127.0.0.1:3000",
    # Production origins come from the ALLOWED_ORIGINS env (comma-separated),
    # e.g. "https://aerostator.com" — set per deployment, nothing hardcoded.
] + [o.strip() for o in _os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]

# WHOSE machine is this request about?  (migration Stage 1)
#
# Added FIRST, so it ends up INNERMOST: every handler that actually runs has its
# workspace resolved, and the tier gate's own 401/403 — which never reach a
# handler — cost nothing.  With ``WORKSPACES_ROOT`` unset (this workstation) the
# middleware does not even read the headers and every call resolves to the
# process config, exactly as before.
# THE FULL-CONSTRUCTION BOUNDARY on every JSON answer (re-audit R1,
# 2026-10-20): installed BEFORE the resolver so it is innermost — it runs inside
# the request's workspace and caller — and strips the CAD-measured bearing basis
# (``bearings.thermal_path`` and what the thermal model echoes of it) from any
# answer to a caller without the NDA + verification gate.
from motor_ai_sim import construction_privacy as _construction_privacy
_construction_privacy.install(app)

from motor_ai_sim.workspace import install_workspace_resolver
install_workspace_resolver(app)

# Tier gate NEXT (inner), CORS LAST (outer) so 401/403 from the gate still
# carry CORS headers — otherwise the browser shows a CORS error, not the 403.
from motor_ai_sim.auth import install_role_gate
install_role_gate(app)

# Two regions (docs/regions/DESIGN.md): the wrong-region answer (421) for a signed-in account of the other region.  Inside
# CORS (the 421 carries CORS headers); inactive unless MOTRES_REGION_GUARD=1 and a peer is configured.
from motor_ai_sim.regions import guard as _region_guard
_region_guard.install(app)

# How long a body without a sign-in may be: outside the gate and every reader of the body, inside CORS.
from motor_ai_sim import body_limit as _body_limit
_body_limit.install(app)

# Path-traversal guard (audit 2026-09-29 #7): OUTSIDE the gate and the
# resolver, inside CORS, so a '..' / encoded-slash / absolute-path request is
# refused before anything resolves a name — and the 400 still carries CORS.
from motor_ai_sim import safe_paths as _safe_paths
_safe_paths.install(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Download routes speak through response headers; CORS hides everything but
    # the six simple ones, so the browser saw neither the filename nor which
    # FreeCAD bundle kind it got (App Control fallback, 2026-09-14).
    expose_headers=["Content-Disposition", "X-Bundle-Kind", "X-Bundle-Reason", "X-Not-Recorded", "X-Not-Recorded-Holder"],
)

# Admin -> Servers: API/MCP latency ring (motor_ai_sim.cluster_monitor).
from motor_ai_sim import cluster_monitor as _cluster_monitor
_cluster_monitor.install(app)

# /mcp — the MCP server for external AI agents.  Added LAST = OUTERMOST, so an
# agent-key request never meets the session-token tier gate / workspace
# resolver: McpGate authenticates it itself (motor_ai_sim.mcp_app).
try:
    from motor_ai_sim import mcp_app as _mcp_app
    _mcp_app.install(app)
    _MCP_OK = True
except ImportError as _e:                                # pragma: no cover
    logging.getLogger(__name__).error("MCP disabled (package missing): %s", _e)
    _MCP_OK = False


# An unresolvable material ASSIGNMENT is a bad request, not a server fault: the
# name came from the shared config or from the request's own `mat=` override,
# and the only useful answer names it.  Registered app-wide so every physics
# route reports it the same way instead of a 500 stack trace — the failure it
# replaces was a log.warning nobody saw plus silently different physics (a 9x
# wrong shaft eddy loss; docs/SOLVER_TRIALS_2026-07-30.md F6).
@app.exception_handler(UnknownMaterialError)
async def _unknown_material_handler(request, exc: UnknownMaterialError):
    return JSONResponse(status_code=400,
                        content={"detail": f"unknown material: {exc}",
                                 "code": "material.unknown",
                                 "params": {"name": str(exc)}})


# Every HTTPException answer also carries a stable `code` + `params` beside the
# unchanged English `detail`, so the localised web can translate it
# (docs/I18N.md).  Existing clients keep reading `detail`.
from motor_ai_sim import api_errors as _api_errors  # noqa: E402
_api_errors.install(app)


# A store file that exists but cannot be read is never written over
# (json_store.mutate_json): the change is refused, and the person is told that
# nothing was saved instead of getting a bare 500.
from motor_ai_sim.json_store import StoreUnreadable as _StoreUnreadable  # noqa: E402


@app.exception_handler(_StoreUnreadable)
async def _store_unreadable_handler(request, exc: _StoreUnreadable):
    return JSONResponse(status_code=503,
                        content=_api_errors.error_body(503, str(exc)))


app.include_router(geometry_router)
app.include_router(fusion_router)
app.include_router(pipeline_router)
app.include_router(simulation_router)
app.include_router(cogging_router)   # /api/simulation/cogging/*: no-load cogging torque of a configuration (owner 2026-10-26)
app.include_router(static3d_router)
app.include_router(field3d_router)   # /api/static3d/runs: 3-D field runs of the motor in work
app.include_router(mechanical_router)
# /api/panel_settings — the server-side memory of every tab's input fields (the
# same bargain the Simulation tab has with the config): see routes/panel_settings.
app.include_router(panel_settings_router)
# /api/thermal — split out of the simulation router on 2026-09-07 so the Thermal
# tab has the same contract the Mechanical one has (last result, mesh preview,
# timings).  Registered next to it deliberately: they are siblings.
app.include_router(thermal_router)
app.include_router(flow_router)      # /api/thermal/flow/*: flow and heat (CFD) of a catalogue motor
# /api/coupled — the EM<->thermal ORCHESTRATOR (2026-09-08, user: "don't mix
# everything together, we need an orchestrator").  A THIRD router above the two solvers, not a
# route inside either: it calls get_fem_transient and solve_thermal_field through
# their own public entry points and iterates the winding / magnet temperatures to
# the fixed point.  Neither solver learns about the other, and with the
# Electromagnetic tab's toggle off nothing here is reachable at all.
app.include_router(coupled_router)
# /api/controller — the INVERTER (2026-09-22, owner: "let's start building the
# inverter module ... so we can combine bridges however we need to").
# A fourth analysis router beside coupled/thermal/mechanical: a device card
# library, a coil->bridge map, the loss and junction-temperature arithmetic over
# them, and the waveform the motor will be fed with in Stage 2.  It solves no
# field and writes nothing but the duty's own `controller` block.
app.include_router(controller_router)
# /api/controllers - the catalogue of COMPLETE commercial controllers (DTI HV-850, ...): read-only reference data the
# Development specification picks its controller from; served by the API process, not the worker.
app.include_router(controller_catalog_router)
# /api/bearings — the catalogue, and the MECHANICAL half of the loss picture
# (SKF frictional moment + rotor windage).  Analytics only: it never solves a
# field and never writes; the machine's own bearing assignment is written by
# PATCH /api/family/config/{die}/{cfg}/bearings, next to its battery.
app.include_router(bearings_router)
app.include_router(wire_stock_router)
# /api/propellers — the propeller catalogue + slipstream cooling air (read-only,
# closed-form; docs/PROPELLER_CATALOG_2026-10-05.md)
app.include_router(propellers_router)
app.include_router(flight_router)   # /api/flight/*: multirotor flight simulation (Simulation > Flight)
app.include_router(structural_router)   # /api/structural/{project}/*: strength of any part (Simulations > Mechanical > Any part)
# Gear and gearbox module, stage 2 (2026-11-26): /api/gears/* calculation routes, staff only, no storage
from motor_ai_sim.routes.gears import router as gears_router
app.include_router(gears_router)
from motor_ai_sim.routes.gears_store import router as gears_store_router   # stage 3: saved gearbox records
app.include_router(gears_store_router)
from motor_ai_sim.routes.gears_drivetrain import router as gears_drivetrain_router   # stage 4: gearbox + motor saved points
app.include_router(gears_drivetrain_router)
app.include_router(optimization_router)
app.include_router(optimization_runs_router)   # /api/optimization/runs: saved optimisation runs per motor
app.include_router(display_state_router)   # /api/display-state: Active / Parked / Archived for staff lists
app.include_router(overview_router)   # /api/overview: the owner's Overview (admins)
app.include_router(job_status_router)   # /api/catalog/jobs: running work per motor and server (admins, read-only)
app.include_router(production_lifecycle_router)   # /api/production-lifecycle: prepared / in production / finished (admins set)
app.include_router(die_archive_router)   # /api/die-archive: archive a workspace / published die (admins)
from motor_ai_sim.routes.config_archive import router as config_archive_router
app.include_router(config_archive_router)   # /api/config-archive: archive / restore ONE configuration (admins, owner 2026-11-22)
app.include_router(designation_router)   # /api/designation: the standard motor name, from the parameters
app.include_router(presets_router)
app.include_router(catalog_cards_router)   # before the motor catalog: /api/catalog/cards/*
app.include_router(catalog_router)
app.include_router(saved_sims_router)
app.include_router(freecad_router)
app.include_router(cad_editor_router)
app.include_router(family_router)
app.include_router(takes_router)
app.include_router(motor_revisions_router)   # /api/motor-revisions: product revisions Rev A, Rev B ... of a motor (owner 2026-10-27)
app.include_router(motor_view_router)
app.include_router(report_router)
app.include_router(my_motors_router)
app.include_router(auth_local_router)
app.include_router(newsletter_router)
app.include_router(notices_router)
app.include_router(comm_prefs_me_router)
app.include_router(comm_prefs_token_router)
app.include_router(comm_prefs_admin_router)
app.include_router(sweep_config_router)
app.include_router(account_router)
app.include_router(account_data_router)
app.include_router(assistant_conversations_router)
app.include_router(admin_router)
app.include_router(admin_analytics_router)
app.include_router(admin_analytics_accounts_router)
app.include_router(activity_router)
app.include_router(activity_admin_router)
app.include_router(model3d_router)
app.include_router(construction_router)
app.include_router(nda_router)
app.include_router(legal_router)
app.include_router(legal_admin_router)      # GET /api/admin/legal/{id}/pdf: an account acceptance as a PDF
app.include_router(agreement_router)
app.include_router(agreement_admin_router)
app.include_router(dataset_exclusions_router)
app.include_router(verification_router)
app.include_router(verification_admin_router)
app.include_router(data_sharing_router)
app.include_router(cluster_router)
from motor_ai_sim.routes.regions import router as regions_router
app.include_router(regions_router)   # /api/region, /api/peer/v1/*, /api/admin/regions*: two regions, stage 1 (docs/regions/DESIGN.md)
from motor_ai_sim.routes.regions_sync import router as regions_sync_router
app.include_router(regions_sync_router)   # /api/peer/v1/catalog/extracts, /foreign/*: two regions, stage 2 (docs/regions/DESIGN.md)
app.include_router(compute_nodes_router)
app.include_router(compute_nodes_admin_router)
app.include_router(support_router)
app.include_router(public_motors_router)   # GET /api/public/motors: the landing page's motor preview (anonymous)
app.include_router(public_documents_router)   # GET /api/public/documents: manuals and declarations for the public site (anonymous)
app.include_router(modules_router)
app.include_router(messages_router)   # GET /api/messages/unread: unread-message counts for the main menu (owner 2026-10-28)
# /api/system/graph - the Simulations > System view (engineer + admin, read-only)
app.include_router(system_graph_router)
app.include_router(components_router)
app.include_router(kernel_router)
# Stage 4: the queue's own surface — what is running, queued and finished FOR
# THIS CALLER, and the one owner-checked cancel every Stop button delegates to.
app.include_router(jobs_router)
# /api/history — the persistent "don't recompute this" layer (2026-09-22):
# browse, load and delete the last few results of each solve kind that has
# wired itself into motor_ai_sim.run_history (today: mechanical.rotor_stress).
app.include_router(history_router)
# /api/agent_keys — "Access for agents": per-user MCP keys (2026-09-28).
app.include_router(agent_keys_router)
app.include_router(admin_agent_keys_router)
# OAuth 2.1 for MCP connectors (Stage 2): /.well-known/*, /oauth/*, /api/oauth/*.
from motor_ai_sim.routes.oauth import router as oauth_router
app.include_router(oauth_router)
# Plain-HTTP MCP discovery: /.well-known/mcp.json (server card), /llms.txt.
from motor_ai_sim.routes.mcp_discovery import router as mcp_discovery_router
app.include_router(mcp_discovery_router)
# MCP Stage 3: the owner's view of his agents' DRAFT machines (Motors tab,
# Configure) — /api/agent_designs.
from motor_ai_sim.routes.agent_designs import router as agent_designs_router
app.include_router(agent_designs_router)
# Production module (stage 1): /api/production and /api/admin/production
from motor_ai_sim.production.routes import router as production_router
from motor_ai_sim.production.admin_routes import router as production_admin_router
app.include_router(production_router)
from motor_ai_sim.production.checklist_routes import router as production_checklist_router; app.include_router(production_checklist_router)   # mass-production checklist
from motor_ai_sim.production.motor_spec_routes import router as production_motor_spec_router; app.include_router(production_motor_spec_router)   # motor specification table
from motor_ai_sim.production.offers_routes import router as production_offers_router; app.include_router(production_offers_router)   # supplier quotes + My parts (owner 2026-12-15)
from motor_ai_sim.production.invoice_routes import router as production_invoice_router; app.include_router(production_invoice_router)   # factory invoice -> reviewed proposal (owner 2026-11-30)
from motor_ai_sim.production.order_routes import router as production_order_router, link_router as production_order_link_router; app.include_router(production_order_router); app.include_router(production_order_link_router)   # BOM Order mode: package + PO draft (owner 2026-11-30)
from motor_ai_sim.production.board_routes import router as production_board_router; app.include_router(production_board_router)   # file set of a circuit board revision (owner 2026-12-25)
from motor_ai_sim.production.assistant_routes import router as production_assistant_router; app.include_router(production_assistant_router)   # cards of the assistant (owner 2026-12-25)
from motor_ai_sim.assistant_mine_routes import router as assistant_mine_router; app.include_router(assistant_mine_router)   # its cards that belong to no project and no production
from motor_ai_sim.production.orders_all import router as orders_all_router; app.include_router(orders_all_router)   # Orders: every order the caller may see (owner 2026-12-17)
from motor_ai_sim.production.shop_routes import router as shop_orders_router; app.include_router(shop_orders_router)   # shop orders: outside purchases, never sent (2026-12-17)
from motor_ai_sim.production.stock_routes import router as stock_router; app.include_router(stock_router)   # stock: to_stock of received shop orders + corrections (2026-12-17)
from motor_ai_sim.production.confirm_routes import router as confirm_router; app.include_router(confirm_router)   # confirmation of every production change (2026-12-17)
from motor_ai_sim.production.public_document_routes import router as public_document_admin_router; app.include_router(public_document_admin_router)   # a document on the public site: admin only (2026-12-23)
app.include_router(production_admin_router)
# Development projects share the Production module's authentication conventions.
from motor_ai_sim.development.routes import router as development_router
from motor_ai_sim.development.admin_routes import router as development_admin_router
from motor_ai_sim.development.motors import router as development_motors_router
from motor_ai_sim.development.activity import router as development_activity_router
app.include_router(development_router)
app.include_router(development_admin_router)
from motor_ai_sim.development.cost_estimate_routes import router as development_cost_estimate_router
app.include_router(development_cost_estimate_router)   # admin-only project cost estimate (owner 2026-11-02)
from motor_ai_sim.development.quote_routes import router as development_quote_router
app.include_router(development_quote_router)   # GET /api/projects/{id}/quote: the shared quote, project members + admins only
from motor_ai_sim.development.timeline_routes import router as development_timeline_router, admin_router as development_timeline_admin_router
app.include_router(development_timeline_router)   # GET /api/projects/{id}/timeline: plan + forecast, project members + admins only
app.include_router(development_timeline_admin_router)   # /api/admin/projects/{id}/timeline: admin edit, seed, baseline
from motor_ai_sim.routes.chat_integration import router as chat_integration_router
from motor_ai_sim.development.project_model3d import router as development_model3d_router
app.include_router(chat_integration_router)   # /api/integrations/chat/*: signed calls of the chat server (routes/chat_integration.py)
app.include_router(development_model3d_router)   # /api/projects/{id}/model3d: the uploaded STEP of the project, tab "3D model" (owner 2026-11-22)
from motor_ai_sim.development.project_cad import router as development_cad_router
app.include_router(development_cad_router)   # /api/projects/{id}/cad: parametric models for the embedded editor, administrators only (prototype 2026-12-28)
from motor_ai_sim.development.project_schema_routes import router as development_schema_router
app.include_router(development_schema_router)   # /api/projects/{id}/schemas: the interactive diagrams, tab "Schemas" (owner 2026-12-26)
from motor_ai_sim.development.project_contract import router as development_contract_router
app.include_router(development_contract_router)   # /api/projects/{id}/contract: section "Contract", owner + staff + sees_prices (owner 2026-11-22)
from motor_ai_sim.development.certification import router as development_certification_router, standards_router as certification_standards_router
app.include_router(development_certification_router)   # /api/projects/{id}/certification: what safety testing and certification the customer needs (owner 2026-12-05)
app.include_router(certification_standards_router)      # /api/certification/standards: the list the form chooses from, admin-editable
from motor_ai_sim.development.project_contract import scheme_router as contract_scheme_router
app.include_router(contract_scheme_router)   # /api/contract-scheme: the staff scheme in the shared store (admins, 2026-11-22)
from motor_ai_sim.development.contract_templates import router as contract_templates_router
app.include_router(contract_templates_router)   # /api/contract-templates: the standard agreement of every project (admins, owner 2026-11-22)
app.include_router(development_motors_router)
app.include_router(development_activity_router)      # GET /api/projects/{id}/activity: live runs on the project's motors
from motor_ai_sim.development.productions import router as development_productions_router
app.include_router(development_productions_router)   # GET /api/projects/{id}/productions: productions of the linked motors
from motor_ai_sim.development.spec_assistant_routes import router as development_spec_assistant_router
app.include_router(development_spec_assistant_router)  # Specification side panel: assistant turn + proposals (apply: spec editors only)
# Activity digests (owner 2026-10-26): settings, unsubscribe link, Admin -> Digests (the only place a digest is sent)
from motor_ai_sim.digest.routes import router as digest_router, admin_router as digest_admin_router
app.include_router(digest_router)
app.include_router(digest_admin_router)
# Owner's daily report (owner 2026-10-27): preview + send-now, admin only, to the owner's address only
from motor_ai_sim.owner_report.routes import router as owner_report_router
app.include_router(owner_report_router)
# Owner queue (2026-11-25): decisions / questions / messages agents post for the owner; agent side = own oq_ bearer
from motor_ai_sim.routes.owner_queue import router as owner_queue_router
app.include_router(owner_queue_router)
# Tests (owner 2026-10-26): measured data per configuration, compared with the simulation of the same point -
# /api/motor-tests/{die}/{config} (production side) and /api/projects/{id}/motors/tests (read-only project view)
from motor_ai_sim.motor_tests.routes import router as motor_tests_router, project_router as motor_tests_project_router
app.include_router(motor_tests_router)
app.include_router(motor_tests_project_router)
# Directory module: /api/admin/directory
from motor_ai_sim.directory.routes import router as directory_admin_router
app.include_router(directory_admin_router)
# Design assistant (pilot 2026-10-18): /api/design-agent, /api/admin/design-agent/usage
from motor_ai_sim.routes.design_agent import router as design_agent_router
app.include_router(design_agent_router)
# MOTRES ERP export (2026-10-18): /api/erp-export/directory, /api/erp-export/motor-prices, /api/erp-export/orders (service token)
from motor_ai_sim.routes.erp_export import router as erp_export_router
app.include_router(erp_export_router)
# Live status for module-wise deploys (2026-10-18): /api/admin/live, /api/notice
from motor_ai_sim.routes.live import router as live_router
app.include_router(live_router)
# The compute worker's state + drain switch (deploy stage 2); closed to everything but loopback / the internal key.
from motor_ai_sim.routes.worker_state import router as worker_state_router
app.include_router(worker_state_router)
from motor_ai_sim.roles import InstanceHeaderMiddleware as _InstanceHeaderMiddleware
app.add_middleware(_InstanceHeaderMiddleware)
from motor_ai_sim.live_status import InflightMiddleware as _InflightMiddleware
app.add_middleware(_InflightMiddleware)
# Web agent-key accounting wraps queue, path and role-gate responses so one
# request receives one quota charge and one JSONL audit line.
from motor_ai_sim.auth import install_web_api_key_middleware
install_web_api_key_middleware(app, allowed_origins=_ALLOWED_ORIGINS)
# Idle-session context (owner 2026-10-20): which request is user activity, and X-Auth-Reason on an idle-closed token.
from motor_ai_sim.session_activity import SessionContextMiddleware as _SessionContextMiddleware
app.add_middleware(_SessionContextMiddleware)
# A filing the take rule refused is said in the answer (recorded: false + not_recorded), never silent (owner 2026-11-30).
from motor_ai_sim.not_recorded import NotRecordedMiddleware as _NotRecordedMiddleware
app.add_middleware(_NotRecordedMiddleware)
# Which take a request works in (X-Take-Id -> a ContextVar): the holder's working layer (owner 2026-11-30).
from motor_ai_sim.takes import TakeContextMiddleware as _TakeContextMiddleware
app.add_middleware(_TakeContextMiddleware)
# A Host that is no plain host name is answered with 400 before anything else reads the request.  Keep this one last = outermost.
_safe_paths.install_host_guard(app)


# (There is no FEM worker pool to warm any more.  It existed to hide the
# remesh-per-frame transient's ~11 s-per-frame gmsh build behind N processes,
# each paying a ~5 s cold-import of gmsh + scikit-fem at server start.  The
# sliding band meshes ONCE and solves every frame on that mesh, so the pool —
# and the couple of dozen idle python processes it kept alive for the server's
# lifetime — went with the remesh path.)


@app.get("/")
def root():
    return {
        "name": "Motor Geometry API",
        "version": "0.1.0",
        "endpoints": [
            "/api/geometry",
            "/api/geometry/summary",
            "/api/materials",
            "/api/materials/library",
            "/api/materials/library/{category}",
            "/api/materials/library/{category}/{name}",
            "/api/config",
            "/api/simulation/status",
            "/api/simulation/run",
            "/api/simulation/result/{job_id}",
            "/api/simulation/config",
        ],
    }


@app.get("/api/health")
def health_check():
    # Liveness only (see the comment on this route in deploy/Dockerfile.api):
    # "status" stays unconditionally "healthy" even if the mkl block below
    # shows PARDISO disabled -- every solver has a SciPy fallback, so an
    # unsafe threading layer is a diagnostics fact, not an outage. Both
    # fields are cheap: MKL_THREADING_LAYER is one env read and
    # libiomp5_mapped() is one small /proc/self/maps read, so this stays
    # fine to poll every 30 s (deploy/Dockerfile.api HEALTHCHECK).
    from motor_ai_sim.simulation.pardiso_threading_guard import (
        pardiso_threading_status, libiomp5_mapped)
    status = pardiso_threading_status()
    from motor_ai_sim import roles as _roles
    try:
        from motor_ai_sim.routes.optimization import cogging_identity_status as _cis
        _cog = _cis()
    except Exception as _e:                                 # noqa: BLE001
        logging.getLogger(__name__).error("cogging identity status failed: %s", _e)
        _cog = {"ok": False, "reason": "error"}
    return {
        "status": "healthy",
        "cogging_identity": _cog,
        # deploy stage 2: which process answered (the blue-green switch and the worker update check these)
        "role": _roles.role(), "instance": _roles.instance(), "build": _roles.build_id(),
        "mkl": {
            "threading_layer": status["layer"],
            "pardiso_safe": status["safe"],
            "libiomp5_mapped": libiomp5_mapped(),
        },
    }


_ASSIGNABLE_PARTS = {'stator_core', 'slot', 'rotor_core', 'magnet', 'shaft',
                     'slot_insulation', 'wire_insulation',
                     # carbon-fibre retaining ring; only exists when
                     # sleeve_thickness > 0, see GET /api/materials
                     'sleeve'}
# The config THIS PROCESS is pointed at — ``MOTOR_AI_SIM_CONFIG`` included.
#
# 2026-09-15.  This was a hardcoded ``Path(__file__)…/config/motor_config.yaml``,
# bound at import and immune to the redirect, and four handlers WRITE through it:
# PATCH /api/materials, PATCH /api/parts, PATCH /api/winding and
# PATCH /api/mesh/config.  A redirected process (a test, an in-process sandboxed
# run) therefore reassigned the steel, restated a part, rewired the winding or
# re-meshed THE MACHINE THE USER HAS LOADED — the one thing the redirect exists
# to make impossible (config.py, after the 2026-08-06 incident).
#
# ``DEFAULT_CONFIG_PATH`` already resolves the env var, so with no env var set
# this is byte-identical to the old constant and the live API is unchanged.  It
# stays a module ATTRIBUTE because tests monkeypatch it by name
# (tests/test_family_activate_mesh_sync.py).
#
# 2026-09-15, migration Stage 1: resolved PER CALL against the caller's
# workspace, so on a multi-user server these four writers edit the machine of
# whoever asked.  The name survives — a monkeypatched value in the module dict
# wins over the resolver, and ``__getattr__`` answers a plain read.
def _config_path() -> Path:
    _ov = globals().get("_CONFIG_PATH")
    if _ov is not None:
        return Path(str(_ov))
    from motor_ai_sim.config import config_path as _resolve_cfg_path
    return Path(str(_resolve_cfg_path()))


def __getattr__(name):
    if name == "_CONFIG_PATH":
        return _config_path()
    raise AttributeError(name)


class MaterialAssignment(BaseModel):
    part: str
    material: str


@app.get("/api/materials")
def get_materials():
    try:
        out = dict(get_material_assignments() or {})
        # A part introduced after every machine in the field was saved has no
        # entry in any `materials:` block, so the Materials tab would show it as
        # unassigned and the solver would run on a bare density constant.  Fill
        # the code default in — but ONLY when the part actually EXISTS on this
        # machine (sleeve_thickness > 0).  Adding it unconditionally would put a
        # new key into the ?mat= payload of every request, moving the physics
        # fingerprint of every machine and marking stored duty results as
        # "computed on an older build" for a part that is not there.
        try:
            from motor_ai_sim.materials import DEFAULT_PART_MATERIAL
            from motor_ai_sim.config import get_geometry_params
            _geo = get_geometry_params().to_dict()
            if float(_geo.get("sleeve_thickness", 0.0) or 0.0) > 0.0:
                out.setdefault("sleeve", DEFAULT_PART_MATERIAL["sleeve"])
        except Exception:      # noqa: BLE001 — a default is a convenience
            pass
        return out
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _yaml_text(value: str) -> str:
    """A text as ONE YAML value: as it is when YAML reads the same text back, quoted
    when it does not (a colon, a ``#``, a line break, a name that is a number)."""
    import json as _json
    import yaml as _yaml
    s = str(value)
    try:
        if "\n" not in s and _yaml.safe_load(f"k: {s}") == {"k": s}:
            return s
    except _yaml.YAMLError:
        pass
    return _json.dumps(s, ensure_ascii=False)


def _set_material_in_yaml(content: str, part: str, material: str):
    """Set `part: <material>` inside the `materials:` top-level block.

    Replaces the key when it is there and APPENDS it when it is not.  Appending
    is not a convenience: a part introduced after this config was written (the
    retaining sleeve) exists in the code and in the geometry but in no
    `materials:` block anywhere, so a replace-only writer would refuse every
    assignment to it — the Materials tab would offer the row and the save would
    500.  Same reason the geometry writer honours SCHEMA_FALLBACK.

    Returns (new_content, wrote_bool).
    """
    lines = content.splitlines(keepends=True)
    material = _yaml_text(material)
    in_materials = False
    replaced = False
    result = []
    blk_start = None            # index in `result` of the `materials:` line
    blk_end = None              # index in `result` just past the block's last entry
    indent = "  "
    for line in lines:
        if re.match(r'^materials\s*:', line):
            in_materials = True
            blk_start = len(result)
        elif in_materials and re.match(r'^\S', line):
            in_materials = False  # exited the block
            blk_end = len(result)

        if in_materials and blk_start is not None and len(result) > blk_start:
            m_i = re.match(r'^(\s+)\S', line)
            if m_i:
                indent = m_i.group(1)
                blk_end = len(result) + 1

        if in_materials and not replaced:
            m = re.match(rf'^(\s+{re.escape(part)}\s*:\s*)(.*)$', line)
            if m:
                line = m.group(1) + material + '\n'
                replaced = True

        result.append(line)

    if replaced or blk_start is None:
        return ''.join(result), replaced
    at = blk_end if blk_end is not None else len(result)
    result.insert(at, f"{indent}{part}: {material}\n")
    return ''.join(result), True


@app.patch("/api/materials")
def update_material(assignment: MaterialAssignment):
    """Assign a library material to a motor part, saved to motor_config.yaml."""
    if assignment.part not in _ASSIGNABLE_PARTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown part '{assignment.part}'. Valid: {sorted(_ASSIGNABLE_PARTS)}"
        )
    from motor_ai_sim.routes import family as _fam
    _take_cfg = _fam.take_material_target(assignment.part)          # inside a take the assignment also goes into the layer's configuration (409 when it is locked: before anything is written)
    try:
        def _assign(content: str) -> str:
            new_content, replaced = _set_material_in_yaml(content, assignment.part, assignment.material)
            if not replaced:
                raise ValueError(f"Key '{assignment.part}' not found under materials: in config")
            return new_content
        edit_config_text(_assign, _config_path())
        clear_config_cache()
        # A different steel / magnet is a DIFFERENT MACHINE: the field, the
        # losses and the torque all move.  The physics caches are keyed on a
        # fingerprint that covers this, but an entry solved with the old
        # assignment left sitting beside the new one is exactly what the
        # relaxed snapshot lookup will serve (incident 2026-09-03: G2-L40
        # reported "+3.8 %" off the previous steel).  Drop them here.
        try:
            from motor_ai_sim.routes.simulation import clear_simulation_caches
            clear_simulation_caches(reason="material assignment changed")
        except Exception:
            pass
        try:
            from motor_ai_sim.routes.takes import _live_changed
            _live_changed()
        except Exception:
            logging.getLogger(__name__).warning("material: live-behind pruning failed", exc_info=True)
        out = {"status": "ok", "assignments": get_material_assignments(reload=True)}
        if _take_cfg is not None:
            out["take_config"] = _fam.take_write_material(_take_cfg, assignment.part, assignment.material)
        return out
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Per-part accounting state (included / reference / excluded) ───────────
# Rides the SAME config file and the SAME per-request channel as the material
# assignment above; see motor_ai_sim.part_states for why.


from motor_ai_sim.part_states import config_part_states as _config_part_states


class PartStateAssignment(BaseModel):
    part: str
    state: str


@app.get("/api/parts")
def get_part_states_endpoint():
    """``{part: 'reference'|'excluded'}`` — only the parts that are NOT plain
    ``included``.  ``{}`` on an ordinary machine."""
    try:
        from motor_ai_sim.part_states import config_part_states
        return config_part_states()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _set_part_state_in_yaml(content: str, part: str, state: str) -> str:
    """Rewrite the top-level ``parts:`` block with ``part`` set to ``state``.

    The block is created when it does not exist and REMOVED when the change
    leaves every part included — so a default machine's config file is
    byte-identical to one written before this feature, and a diff of the file
    shows the accounting decision rather than an empty scaffold.
    """
    import re as _re
    lines = content.splitlines(keepends=True)
    start = end = None
    current: dict = {}
    for i, line in enumerate(lines):
        if start is None:
            if _re.match(r'^parts\s*:', line):
                start = i
            continue
        if _re.match(r'^\S', line):            # first non-indented line ends it
            end = i
            break
        m = _re.match(r'^\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(\S+)\s*$', line)
        if m:
            current[m.group(1)] = m.group(2).strip('"\'')
    if start is not None and end is None:
        end = len(lines)

    from motor_ai_sim.part_states import normalize_states, INCLUDED
    current = normalize_states(current)
    if state == INCLUDED:
        current.pop(part, None)
    else:
        current[part] = state
    current = {k: v for k, v in current.items() if v != INCLUDED}

    block = ("parts:\n" + "".join(f"  {k}: {current[k]}\n"
                                  for k in sorted(current))) if current else ""
    if start is None:
        if not block:
            return content                     # nothing to add, nothing to do
        sep = "" if content.endswith("\n") or not content else "\n"
        return content + sep + block
    return "".join(lines[:start]) + block + "".join(lines[end:])


@app.patch("/api/parts")
def update_part_state(assignment: PartStateAssignment):
    """Set a part's accounting state, saved to motor_config.yaml.

    ``included`` — ours: in the field, the mass, the inertia, the datasheet.
    ``reference`` — the customer's part sitting in our field (a frameless
    motor's shaft): solved with its assigned material, its losses honestly
    reported, and out of every mass, inertia and per-mass density.
    ``excluded`` — solved as air, weighs nothing, drawn nowhere.
    """
    from motor_ai_sim.part_states import (STATEFUL_PARTS, STATES,
                                          MAGNETICALLY_ACTIVE_PARTS, EXCLUDED)
    if assignment.part not in STATEFUL_PARTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown part '{assignment.part}'. "
                   f"Valid: {sorted(STATEFUL_PARTS)}")
    if assignment.state not in STATES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown state '{assignment.state}'. Valid: {list(STATES)}")
    try:
        edit_config_text(
            lambda content: _set_part_state_in_yaml(content, assignment.part, assignment.state),
            _config_path())
        clear_config_cache()
        # A part turned to air (or handed back to the customer) changes the
        # magnetic circuit AND every mass — the same "different machine" as a
        # geometry edit, so the field / transient / snapshot stores go with it.
        try:
            from motor_ai_sim.routes.simulation import clear_simulation_caches
            clear_simulation_caches(
                reason=f"part state changed ({assignment.part} -> {assignment.state})")
        except Exception:
            pass
        from motor_ai_sim.part_states import config_part_states
        out = {"status": "ok", "parts": config_part_states()}
        # The solver refuses nothing (the user asked for "any part"), but
        # removing a magnetically active part is an experiment, not a
        # packaging choice — say so instead of letting a plausible-looking
        # torque out of the door.
        if (assignment.state == EXCLUDED
                and assignment.part in MAGNETICALLY_ACTIVE_PARTS):
            out["warning"] = (
                f"'{assignment.part}' is magnetically active — solving it as "
                "air removes it from the magnetic circuit. Torque, EMF and "
                "losses below describe that machine, not the real one.")
        return out
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Materials library (EM simulation database) ────────────────────────────

#: The mechanical keys the rotor-stress solver sizes parts with — E along and
#: across the fibres, the shear modulus, Poisson, the three strengths, the
#: isotropic or orthotropic thermal expansion, and the matrix's service ceiling.
_MECH_KEYS = (
    "youngs_modulus_gpa", "youngs_modulus_transverse_gpa",
    "shear_modulus_gpa", "poisson_ratio",
    "tensile_strength_mpa", "compressive_strength_mpa", "yield_strength_mpa",
    "cte_ppm_k", "cte_ppm_k_1", "cte_ppm_k_2", "max_service_temp_c",
)


@app.get("/api/materials/library")
def get_materials_library():
    """Return all available materials from the EM simulation library."""
    try:
        result: dict = {}

        # Steels
        result["steel"] = {}
        for name, m in mat_lib.all_steels().items():
            result["steel"][name] = {
                "description": m.description,
                "form": m.form,
                "sigma": m.sigma,
                "density": m.density,
                "stacking_factor": m.stacking_factor,
                "thickness_mm": m.thickness_mm,
                "core_loss_model": m.core_loss_model,
                "core_loss_kh": m.core_loss_kh,
                "core_loss_kc": m.core_loss_kc,
                "core_loss_ke": m.core_loss_ke,
                "core_loss_curve_unit": m.core_loss_curve_unit,
                "bh_curve": m.bh_curve,
                "core_loss_curves": m.core_loss_curves,
            }

        # Magnets
        result["magnet"] = {}
        for name, m in mat_lib.all_magnets().items():
            result["magnet"][name] = {
                "description": m.description,
                "Br": m.Br,
                "Hc": m.Hc,
                "mu_rec": m.mu_rec,
                "sigma": m.sigma,
                "density": m.density,
                "energy_product_kj_m3": m.energy_product_kj_m3,
                "bh_curve": m.bh_curve,
                # The card's reference temperature and its two reversible
                # coefficients (2026-09-08): a client that builds a ?mat=
                # override from THIS payload must carry them, or a solve at
                # another magnet temperature has nothing to scale from.
                "temperature_c": getattr(m, "temperature_c", None),
                "alpha_br_pct_per_k": getattr(m, "alpha_br_pct_per_k", None),
                "beta_hcj_pct_per_k": getattr(m, "beta_hcj_pct_per_k", None),
                # The card's MAXIMUM WORKING TEMPERATURE (2026-09-16).  It is
                # the number the report judges a magnet by
                # (`report._magnet_limit`) and it was reachable only one card
                # at a time, through /api/materials/library/magnet/{name} —
                # so the duty-cycle editor had no default magnet limit and
                # every cycle was answered with the magnets unjudged unless
                # somebody typed a temperature.  Absent on a card that does
                # not state one; the report's coercivity-class fallback stays
                # where it is, in the report.
                "max_working_temp_c": getattr(m, "max_working_temp_c", None),
                # HOW THE CURVE IS DERIVED at another temperature (2026-10-30):
                # every card is quoted at 20 C and a ?mat= copy of it must
                # regenerate the same curve the library card does.  `ref` is
                # left out — it is re-attached from the copy's own fields.
                "demag_model": ({k: v for k, v in m.demag_model.items() if k != "ref"}
                                if getattr(m, "demag_model", None) else None),
            }

        # Conductors
        result["conductor"] = {}
        for name, m in mat_lib.all_conductors().items():
            result["conductor"][name] = {
                "description": m.description,
                "sigma": m.sigma,
                "resistivity": m.resistivity,
                "density": m.density,
                "thermal_conductivity": m.thermal_conductivity,
                "specific_heat": m.specific_heat,
                "thermal_alpha": m.thermal_alpha,
                "wire_width_mm": m.wire_width_mm,
                "wire_height_mm": m.wire_height_mm,
            }

        # Insulators (insulation / wire enamel) — thermal + cost, EM-inert
        result["insulator"] = {}
        for name, m in mat_lib.all_insulators().items():
            result["insulator"][name] = {
                "description": m.description,
                "sigma": m.sigma,
                "density": m.density,
                "thermal_conductivity": m.thermal_conductivity,
                "specific_heat": m.specific_heat,
                "mu_r": m.mu_r,
            }

        # Coolants / fluids (liquids + air) — properties feed the cooling model
        result["coolant"] = {}
        for name, m in mat_lib.all_coolants().items():
            result["coolant"][name] = {
                "description": m.description,
                "phase": m.phase,
                "density": m.density,
                "specific_heat": m.specific_heat,
                "thermal_conductivity": m.thermal_conductivity,
                "kinematic_viscosity": m.kinematic_viscosity,
                "prandtl": m.prandtl,
                "sigma": m.sigma,
            }

        # ── MECHANICAL, straight off the raw records ──────────────────
        #
        # User 2026-09-10: *"I still don't see the materials' mechanical
        # properties in the catalog"* — and they were right twice over: the card only rendered
        # them for insulators, and this endpoint never sent them at all.
        #
        # Merged from the RAW library rather than from the parsed dataclasses:
        # only some of those carry the mechanical keys and none carries the
        # thermal expansion, while the raw record always has whatever the yaml
        # was written with.  Same source the rotor-stress solver reads
        # (`mechanical.rotor_stress._raw_material`), so the catalogue cannot
        # show one number while the solve uses another.  Absent keys stay
        # absent — a card with no mechanical data grows no empty rows.
        try:
            from motor_ai_sim import materials as _mats
            _raw_lib = _mats._load()   # noqa: SLF001 - the intended loader
            for _cat, _cards in result.items():
                _raw_cat = _raw_lib.get(_cat) or {}
                for _name, _card in _cards.items():
                    _raw = _raw_cat.get(_name) or {}
                    for _k in _MECH_KEYS:
                        _v = _raw.get(_k)
                        if _v is not None:
                            _card[_k] = _v
        except Exception as _e_mech:      # noqa: BLE001 - never break the list
            logging.getLogger(__name__).debug(
                "materials library: mechanical keys skipped (%s)", _e_mech)

        # Merge the admin-managed GLOBAL layer (Firestore) over the built-in
        # library; each entry is tagged _source/_editable. Empty merge locally.
        return materials_store.merge_library(result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/materials/library/{category}")
def get_materials_library_category(category: str):
    """Return materials for a specific category:
    steel | magnet | conductor | insulator | coolant."""
    try:
        valid = {"steel", "magnet", "conductor", "insulator", "coolant"}
        if category not in valid:
            raise HTTPException(status_code=404, detail=f"Unknown category '{category}'")
        names = mat_lib.list_materials(category)[category]  # type: ignore[arg-type]
        return {"category": category, "materials": names}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/materials/library/{category}/{name}")
def get_material_detail(category: str, name: str, temp_c: Optional[float] = None):
    """Return full detail for a single material.

    ``temp_c`` (magnets, 2026-10-30): the card DERIVED at that temperature —
    what the Simulation badge shows beside a typed magnet temperature.  Every
    magnet card is quoted at 20 °C, so without it the badge would show the cold
    card's Br and knee for a hot run."""
    try:
        m = mat_lib.get_material(category, name)  # type: ignore[arg-type]
        if category == "magnet" and temp_c is not None:
            m = m.at_temperature(float(temp_c))  # type: ignore[union-attr]
        import dataclasses
        return dataclasses.asdict(m)
    except mat_lib.MagnetTemperatureError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Global materials library (admin-managed shared layer) ─────────────────────

class GlobalMaterial(BaseModel):
    category: str
    name: str
    props: dict = {}


@app.post("/api/materials/global")
def upsert_global_material(body: GlobalMaterial, admin_user: dict = Depends(require_admin)):
    """Create or update a material in the SHARED (global) library. Admin only.
    Persisted to Firestore `materials_global`, merged over the built-in library."""
    who = admin_user.get("email") or admin_user.get("uid") or "admin"
    try:
        return materials_store.upsert_global(body.category, body.name, body.props, who)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/materials/global/{category}/{name}")
def delete_global_material(category: str, name: str, admin_user: dict = Depends(require_admin)):
    """Delete a material from the shared library (admin only). Deleting a built-in
    hides it (the bundled YAML can't be mutated at runtime)."""
    who = admin_user.get("email") or admin_user.get("uid") or "admin"
    try:
        builtin_names = mat_lib.list_materials(category).get(category, [])
    except Exception:
        builtin_names = []
    try:
        return materials_store.delete_global(category, name, who, builtin_names=builtin_names)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/version")
def get_app_version():
    """App version + build metadata. Single source = repo-root VERSION (baked into
    the image). Lets the frontend display the version and detect frontend/backend
    skew. gitSha/builtAt are stamped at deploy time via env (scripts/release.ps1)."""
    import os
    from pathlib import Path
    version = "0.0.0"
    try:
        version = (Path(__file__).resolve().parent.parent.parent / "VERSION").read_text(
            encoding="utf-8").strip() or version
    except Exception:
        pass
    return {
        "version": version,
        "gitSha": os.environ.get("APP_GIT_SHA", "unknown"),
        "builtAt": os.environ.get("APP_BUILT_AT"),
    }


@app.get("/api/config")
def get_full_config(geo: Optional[str] = None):
    try:
        config = get_config()
        mesh_cfg = config.get("mesh", {})
        sim_cfg = config.get("simulation", {})
        # Per-request geometry override (multi-user): merge the caller's ACTIVE
        # geometry onto the global one so a signed-in user doesn't read the shared
        # sandbox.  Absent/malformed → global config (back-compat).
        geo_dict = params_to_dict(get_current_geometry())
        _ov = None
        if geo:
            try:
                import json as _json
                _o = _json.loads(geo)
                if isinstance(_o, dict) and _o:
                    _ov = _o
                    # the optional keys as the solver's merge (merge_geo_override) resolves them: a whole lamination silent on the
                    # notch flag is notched (merge_machine; no registry key is reset for an inferred override, as before)
                    from motor_ai_sim.geometry.motor_geometry import merge_machine as _mm_full
                    geo_dict = _mm_full(geo_dict, _o, keep_none=True, reset=None)
            except Exception:
                pass
        # Geometry-derived end-winding factor: the mean turn of the tooth coil built by
        # the one coil rule for THIS geometry (masses.end_winding_factor, owner 2026-10-30),
        # recomputed from the (possibly overridden) geometry so the UI cell stays in sync.
        _kcoil = None
        try:
            from motor_ai_sim.simulation.geometry_2d import params_from_config as _pfc
            from motor_ai_sim.simulation.fem_solver_2d import end_winding_factor_geom as _ewf
            from motor_ai_sim.simulation.geometry_2d import merge_geo_override as _mgo
            # merge_geo_override, not a dict-update — same reason as everywhere
            # else the two tiers meet: the config's DERIVED fields must not
            # survive next to the override's primaries.
            _kgeo = _mgo(dict(config.get("geometry", {})), _ov)
            _kp = _pfc(geo_override=_ov)
            _kend = round(float(_ewf(_kp, _kgeo)), 3)
            try:
                from motor_ai_sim.masses import cad_coil_dimensions as _ccd
                _cd = _ccd(_kp, _kgeo)
                # What the Simulation tab shows beside the number: where the coil came
                # from and its shape, plus the semicircle as a named comparison only.
                _kcoil = {
                    "source": _cd.get("coil_source"),
                    "profile": _cd.get("coil_profile"),
                    # "rule" = the one coil rule (coil_build.coil_rule) - no CAD profile on this path
                    "kind": _cd.get("coil_kind"),
                    "typed_keys": _cd.get("coil_typed") or [],
                    # the keys the loaded CONFIGURATION sets itself (its coil_overrides, owner 2026-11-02)
                    "config_keys": _cd.get("coil_config_keys") or [],
                    "wire_beng_r_mm": round(float(_cd["wire_beng_r_mm"]), 4),
                    "coil_straight_extra_mm": round(float(_cd["coil_straight_extra_mm"]), 4),
                    "coil_lead_total_mm": round(float(_cd["coil_lead_total_mm"]), 4),
                    "turns_per_coil": int(_cd["turns_per_coil"]),
                    "mean_turn_length_mm": round(float(_cd["mean_turn_length_mm"]), 3),
                    "k_end_semicircle": round(float(_cd["k_end_semicircle"]), 3),
                    "k_end_template": round(float(_cd["k_end_template"]), 3),
                }
            except Exception:                   # noqa: BLE001 — the details never block the number
                _kcoil = None
        except Exception:
            _kend = 0.0
        return {
            "geometry": geo_dict,
            "materials": get_material_assignments(),
            # {} on an ordinary machine; names the parts that are the
            # customer's (`reference`) or absent (`excluded`).
            "parts": _config_part_states(),
            "mesh": {
                "n_radial": mesh_cfg.get("n_radial", 10),
                "n_angular": mesh_cfg.get("n_angular", 64),
                "n_angular_slots": mesh_cfg.get("n_angular_slots", 8),
            },
            "simulation": {
                "max_current": sim_cfg.get("max_current", 10.0),
                "frequency": sim_cfg.get("frequency", 50.0),
                "rpm": sim_cfg.get("rpm", 2000),
            },
            "end_winding_factor": _kend,
            "end_winding_coil": _kcoil,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Winding connection ────────────────────────────────────────────────────────

# ONE definition of the label and its parser, in motor_ai_sim.winding — the
# solver needs them too (it takes a per-request `connection=` now) and cannot
# import FastAPI to get them.
from motor_ai_sim.winding import connection_label as _conn_label  # noqa: E402


def _winding_connections(num_slots: int):
    """Valid series/parallel winding connections for a 3-phase SINGLE-LAYER
    winding: coils per phase C = num_slots / 6, and every factor pair
    (n_series x n_parallel = C) is an option (n_parallel = parallel paths).
    e.g. 12 slots -> C=2 -> 2S, 2P ; 24 -> C=4 -> 4S, 2S-2P, 4P ;
    36 -> 6S, 3S-2P, 2S-3P, 6P ; 48 -> 8S, 4S-2P, 2S-4P, 8P.
    One definition: motor_ai_sim.winding.connection_options."""
    from motor_ai_sim.winding import connection_options
    return connection_options(num_slots)


class WindingConfigPatch(BaseModel):
    connection:       Optional[str] = None  # slot-dependent, e.g. "4S" | "2S-2P" | "4P"
    n_coils_per_phase: Optional[int] = None
    layers:            Optional[int] = None  # 1 = single-layer, 2 = double-layer
    layout:            Optional[str] = None  # explicit per-slot "A|a|c|C|…" string
    # SIX-PHASE WINDING (owner 2026-09-28): 3 | 6 phases.  6 = the parallel
    # paths split into two in-phase 3-phase sets (winding_sets.py), each star
    # or delta as the duty's Y/Delta says, each on its own inverter.
    phases:            Optional[int] = None  # 3 | 6
    set1_paths:        Optional[str] = None  # "1,2" — "" = the first half
    set_neutrals:      Optional[str] = None  # "isolated" (default) | "common"


def _live_slot_pole_counts(geo: dict) -> tuple:
    """(num_slots, num_poles) of the LIVE geometry block — the segment form
    first (see ``winding.slot_pole_counts``)."""
    from motor_ai_sim.winding import slot_pole_counts
    return slot_pole_counts(geo)


def _current_winding_layout():
    """Return (num_slots, [(phase, dir), ...]) for the live config winding."""
    cfg = get_config()
    geo = cfg.get("geometry", {})
    num_slots, num_poles = _live_slot_pole_counts(geo)
    num_pp    = num_poles // 2
    w = cfg.get("winding", {})
    try:
        from motor_ai_sim.simulation.geometry_2d import build_winding_layout
        lay = build_winding_layout(
            num_slots, num_pp,
            single_layer=(int(w.get("layers", 1)) == 1),
            layout_str=(w.get("layout") or None))
    except Exception:
        lay = []
    return num_slots, lay


#: Serialises every write of the live winding block against the geometry it
#: belongs to: a machine LOAD holds it across the geometry write and the winding
#: write (``PUT /api/geometry/load``), so a concurrent geometry edit's
#: ``reconcile_live_winding`` can never run on the half-loaded machine.
#: Re-entrant: the load calls the winding PATCH from inside its own hold.
WINDING_LOCK = threading.RLock()


def reconcile_live_winding() -> Optional[str]:
    """Make the LIVE winding connection valid for the live slot count after a
    user's own geometry edit (segments, slots per segment).

    A stored connection that no longer factors the new coils per phase (``2S``
    on 48 slots, a stale ``10P``) is re-picked by ``winding.repick_connection``
    and written back.  The note it returns is LOGGED and returned to the caller
    for the log only - no response and no panel shows it (owner 2026-10-30: the
    "set to 8S" captions are gone).  A machine LOAD never reaches this: it
    writes geometry and winding together (``PUT /api/geometry/load``), so no
    half-loaded combination is ever validated.  Never raises: a config the
    writer cannot touch leaves the solve's own validation to refuse it loudly."""
    try:
        from motor_ai_sim.winding import repick_connection
        with WINDING_LOCK:
            cfg = get_config()
            w = dict(cfg.get("winding") or {})
            if not w:
                return None
            num_slots, _ = _live_slot_pole_counts(cfg.get("geometry", {}) or {})
            fixed, note = repick_connection(w, num_slots)
            if note is None:
                # Same machine, label normalised (a two-set winding's per-set
                # "4S" with two paths is 4S-2P): the counts are kept, only the
                # label that the panel and the solve read is made to match them.
                if fixed.get("connection") and fixed.get("connection") != w.get("connection"):
                    _write_winding_updates({"connection": f'"{fixed["connection"]}"'})
                    logging.getLogger("motor_ai_sim.winding").info(
                        "winding: connection label %r normalised to %r (same machine)",
                        w.get("connection"), fixed["connection"])
                return None
            _write_winding_updates({
                "connection": f'"{fixed["connection"]}"',
                "n_parallel": str(int(fixed["n_parallel"])),
                "n_series": str(int(fixed["n_series"])),
                "n_coils_per_phase": str(int(fixed["n_coils_per_phase"])),
            })
            logging.getLogger("motor_ai_sim.winding").warning("winding: %s", note)
            return note
    except Exception as e:   # noqa: BLE001
        logging.getLogger("motor_ai_sim.winding").warning("winding: connection re-pick skipped (%s)", e)
        return None


@app.get("/api/winding/config")
def get_winding_config():
    """Return current winding connection + per-slot layout (phase, direction).

    The options and the coils per phase follow the LIVE slot count.  This READ
    never changes the winding (a read that rewrites the machine raced the
    machine load and re-picked the previous machine's connection): a stored
    connection the slot count does not allow is reported as
    ``connection_valid: false`` with the one-line reason in ``connection_error``,
    and the panel shows it as a refusal, never as a silent change."""
    cfg = get_config()
    w = cfg.get("winding", {})
    n_parallel = w.get("n_parallel", 1)
    n_series   = w.get("n_series", 4)
    n_coils    = w.get("n_coils_per_phase", 4)
    # Derived: I_coil = I_phase / n_parallel
    sim        = cfg.get("simulation", {})
    I_phase    = sim.get("max_current", 85.0)
    geo        = cfg.get("geometry", {})
    n_wires    = geo.get("num_wires_per_slot", 14)
    I_coil     = I_phase / n_parallel
    # Ampere-turns per slot are TURNS × coil current, and k wires wound in hand
    # make one turn out of k of the slot's conductors: the slot carries the same
    # copper and the same total conductor current, but n_wires/k times it.
    from motor_ai_sim.winding import (turns_per_coil as _tpc,
                                      wire_parallel_from_geo as _wp_geo,
                                      n_parallel_effective as _npe)
    try:
        wire_parallel = _wp_geo(geo)
        turns_coil = _tpc(geo)
        npar_eff = _npe(n_parallel, geo)
    except ValueError as _wpe:
        raise HTTPException(status_code=422, detail=str(_wpe))
    amp_turns  = turns_coil * I_coil
    num_slots, lay = _current_winding_layout()
    # compact layout string (UPPER=+, lower=−) for the editor field
    layout_str = "|".join(p if d > 0 else p.lower() for p, d in lay)
    return {
        "connection":         _conn_label(n_series, n_parallel),
        "connections":        _winding_connections(num_slots),
        # DERIVED from the live slot count (the stored value is a copy that
        # did not follow segment changes); the stored one rides beside it.
        "n_coils_per_phase":  _coils_per_phase(num_slots),
        "n_coils_per_phase_stored": n_coils,
        "connection_valid":   _conn_error(_conn_label(n_series, n_parallel),
                                          num_slots) is None,
        "connection_error":   _conn_error(_conn_label(n_series, n_parallel), num_slots),
        "n_parallel":         n_parallel,
        "n_series":           n_series,
        "I_phase_Arms":       I_phase,
        "I_coil_Arms":        round(I_coil, 2),
        "amp_turns_per_slot": round(amp_turns, 1),
        # Strands in hand and the SERIES turns they leave (geometry, not a
        # connection — it lives in geometry.wire_parallel).
        "wire_parallel":      int(wire_parallel),
        "turns_per_coil":     int(turns_coil),
        "n_parallel_eff":     int(npar_eff),
        "layers":             int(w.get("layers", 1)),
        "num_slots":          num_slots,
        "layout":             layout_str,
        # per-slot [phase, direction] for the visual phase-map
        "layout_slots":       [[p, d] for p, d in lay],
        **_six_phase_view(w),
    }


def _six_phase_view(w: dict) -> dict:
    """The six-phase fields of GET /api/winding/config: the stored choice and,
    for 6 phases, the sets it resolves to (or the reason it cannot be wired)."""
    out = {"phases": int(w.get("phases") or 3),
           "set1_paths": str(w.get("set1_paths") or ""),
           "set_neutrals": str(w.get("set_neutrals") or "isolated")}
    if out["phases"] == 6:
        from motor_ai_sim.routes.simulation import _six_phase_geometry
        from motor_ai_sim.winding_sets import SixPhaseError, resolve_six_phase
        try:
            slots, poles, sl, lay_s = _six_phase_geometry()
            spec = resolve_six_phase(w, num_slots=slots, num_poles=poles,
                                     single_layer=sl, layout_str=lay_s)
            out["six_phase"] = {k: spec[k] for k in (
                "set1_paths", "set2_paths", "paths_per_set", "slot_set",
                "neutrals", "note")}
        except SixPhaseError as e:
            out["six_phase_error"] = str(e)
    return out


from motor_ai_sim.winding import parse_connection as _parse_connection  # noqa: E402
from motor_ai_sim.winding import (coils_per_phase as _coils_per_phase,  # noqa: E402
                                  connection_error as _conn_error)


def _write_winding_updates(updates: dict) -> None:
    """Write ``updates`` ({key: yaml scalar text}) into the winding block of
    motor_config.yaml (and the simulation.connection mirror), then flush
    the config and simulation caches.  Shared by PATCH /api/winding/config
    and the connection re-pick (``reconcile_live_winding``)."""
    edit_config_text(lambda content: _winding_text(content, updates), _config_path())
    clear_config_cache()
    # A winding change (connection / layers / layout) alters the field & torque,
    # so flush the simulation caches (mesh / field / transient) like a geometry edit.
    if {"connection", "layers", "layout", "phases", "set1_paths",
            "set_neutrals"} & set(updates):
        try:
            from motor_ai_sim.routes.simulation import clear_simulation_caches
            clear_simulation_caches(reason="winding changed")
        except Exception:
            pass
    try:
        from motor_ai_sim.routes.takes import _live_changed
        _live_changed()
    except Exception:
        logging.getLogger(__name__).warning("winding: live-behind pruning failed", exc_info=True)


def _winding_text(content: str, updates: dict) -> str:
    """The machine file's text with ``updates`` in its winding block; 422 when a key is not there."""
    lines   = content.splitlines(keepends=True)
    in_winding = False
    in_sim     = False
    result     = []
    replaced   = set()

    for line in lines:
        if re.match(r'^winding\s*:', line):
            in_winding = True
            in_sim = False
        elif re.match(r'^simulation\s*:', line):
            in_sim = True
            in_winding = False
        elif (in_winding or in_sim) and re.match(r'^\S', line):
            in_winding = in_sim = False

        # simulation.connection is a MIRROR of the winding block's — nothing in
        # the physics reads it (the solver reads cfg["winding"]), but the
        # optimizer's plan and the Stage-D script did, and a mirror that is only
        # written by the other path goes stale: 4S selected here, a 12-hour
        # optimization planned at the 2S-2P the mirror still held.  Keep them
        # equal at the only place the connection changes.
        if in_sim and "connection" in updates:
            m = re.match(r'^(\s+connection\s*:\s*)(.*)$', line)
            if m:
                line = m.group(1) + updates["connection"] + '\n'

        if in_winding:
            for key, val in updates.items():
                m = re.match(rf'^(\s+{re.escape(key)}\s*:\s*)(.*)$', line)
                if m:
                    line = m.group(1) + val + '\n'
                    replaced.add(key)
                    break

        result.append(line)

    # The six-phase keys are new, and an older block may lack the connection
    # counts: a block that has never carried them gains them at its end
    # instead of refusing the change.
    _six_new = [k for k in ("phases", "set1_paths", "set_neutrals", "connection",
                            "n_parallel", "n_series", "n_coils_per_phase")
                if k in updates and k not in replaced]
    if _six_new:
        _out, _inw = [], False
        for _ln in result:
            if re.match(r'^winding\s*:', _ln):
                _inw = True
            elif _inw and re.match(r'^\S', _ln):
                _out.extend(f"  {k}: {updates[k]}\n" for k in _six_new)
                _inw = False
            _out.append(_ln)
        if _inw:
            if _out and not _out[-1].endswith("\n"):
                _out[-1] += "\n"
            _out.extend(f"  {k}: {updates[k]}\n" for k in _six_new)
        result = _out
        replaced.update(_six_new)
    missing = set(updates) - replaced
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"Keys not found in winding: block: {missing}"
        )

    return ''.join(result)


@app.patch("/api/winding/config")
def update_winding_config(patch: WindingConfigPatch):
    """Update winding connection in motor_config.yaml.

    A user's own edit that the slot count does not allow is REFUSED with a
    one-line reason naming the valid connections (400) - never re-picked into
    another connection (8S would double the voltage of a 4S-2P)."""
    with WINDING_LOCK:
        return _apply_winding_patch(patch)


def _apply_winding_patch(patch: WindingConfigPatch) -> dict:
    updates: dict = {}
    _coil_fix = None
    if patch.connection is not None:
        try:
            n_par, n_ser = _parse_connection(patch.connection)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        num_slots, _ = _current_winding_layout()
        opts = _winding_connections(num_slots)
        if (n_par, n_ser) not in {(c["n_parallel"], c["n_series"]) for c in opts}:
            raise HTTPException(
                status_code=400,
                detail=f"Connection '{patch.connection}' invalid for {num_slots} slots. "
                       f"Valid: {[c['label'] for c in opts]}")
        updates["connection"] = f'"{_conn_label(n_ser, n_par)}"'
        updates["n_parallel"]  = str(n_par)
        updates["n_series"]    = str(n_ser)
    if patch.n_coils_per_phase is not None:
        # The count is DERIVED from the slots: a differing value on a 3-phase winding is corrected to the derived
        # one, logged, and the correction is returned in the response.  A winding of another phase layout (six-phase)
        # is not covered by the formula: its value is stored as sent.
        _ns_c, _ = _current_winding_layout()
        _ph_c = patch.phases if patch.phases is not None else (get_config().get("winding") or {}).get("phases")
        _val_c = int(patch.n_coils_per_phase)
        try:
            _three = int(float(_ph_c or 3)) == 3
        except (TypeError, ValueError):
            _three = False
        if _three:
            _want_c = _coils_per_phase(_ns_c)
            if _val_c != _want_c:
                _coil_fix = {"requested": _val_c, "stored": _want_c,
                             "reason": f"{_ns_c} slots give {_want_c} coils per phase"}
                logging.getLogger("motor_ai_sim.winding").warning(
                    "winding: n_coils_per_phase %s corrected to the derived %s (%s)",
                    _val_c, _want_c, _coil_fix["reason"])
                _val_c = _want_c
        updates["n_coils_per_phase"] = str(_val_c)
    if patch.layers is not None:
        if int(patch.layers) not in (1, 2):
            raise HTTPException(status_code=400, detail="layers must be 1 or 2")
        updates["layers"] = str(int(patch.layers))
    if patch.layout is not None:
        from motor_ai_sim.simulation.geometry_2d import parse_winding_layout
        ls = patch.layout.strip()
        if ls == "":
            updates["layout"] = '""'                     # clear → auto-generate
        else:
            parsed = parse_winding_layout(ls)
            num_slots, _ = _current_winding_layout()
            bad = sorted({p for p, _ in parsed if p not in ("A", "B", "C")})
            if bad:
                raise HTTPException(status_code=400,
                    detail=f"invalid phase token(s) {bad} — use A/B/C (UPPER=+, lower=−)")
            if len(parsed) != num_slots:
                raise HTTPException(status_code=400,
                    detail=f"layout has {len(parsed)} slots, expected {num_slots}")
            clean = "|".join(p if d > 0 else p.lower() for p, d in parsed)
            updates["layout"] = f'"{clean}"'

    if patch.phases is not None:
        if int(patch.phases) not in (3, 6):
            raise HTTPException(status_code=400,
                                detail="phases must be 3 or 6 (two 3-phase sets)")
        updates["phases"] = str(int(patch.phases))
    if patch.set1_paths is not None:
        updates["set1_paths"] = '"%s"' % patch.set1_paths.replace('"', "").strip()
    if patch.set_neutrals is not None:
        _nz = patch.set_neutrals.strip().lower() or "isolated"
        if _nz not in ("isolated", "common"):
            raise HTTPException(status_code=400,
                                detail="set_neutrals must be isolated or common")
        updates["set_neutrals"] = _nz

    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    # LOUD six-phase validation (owner rule: never solve an impossible
    # machine): the winding as it WOULD be after this patch must wire as two
    # identical 3-phase sets — odd / single paths, paths that are not copies
    # of each other, an unequal set are refused with the reason.
    _w_after = dict(get_config().get("winding", {}) or {})
    _w_after.update({k: v.strip('"') for k, v in updates.items()})
    if int(_w_after.get("phases") or 3) == 6:
        from motor_ai_sim.routes.simulation import _six_phase_error
        _e6 = _six_phase_error(_w_after)
        if _e6:
            raise HTTPException(status_code=422, detail=_e6)

    _write_winding_updates(updates)
    out = {"status": "ok", "updated": {k: v.strip('"') for k, v in updates.items()}}
    if _coil_fix:
        out["n_coils_per_phase_corrected"] = _coil_fix
    return out


# ── Mesh ──────────────────────────────────────────────────────────────────────

class MeshConfigPatch(BaseModel):
    n_radial:       Optional[int]   = None
    n_angular:      Optional[int]   = None
    n_angular_slots: Optional[int]  = None
    # FEM mesh settings (Mesh tab) — persisted so they survive sessions and are
    # used by every consumer, not just the browser that set them.
    mesh_size_mm:     Optional[float] = None
    min_size_mm:      Optional[float] = None
    outer_air_factor: Optional[float] = None
    gap_layers:       Optional[float] = None
    normal_deviation: Optional[float] = None
    n_sectors:        Optional[int]   = None


@app.get("/api/mesh/config")
def get_mesh_config():
    """Return mesh config — collocation points + the FEM mesh settings (persisted
    in motor_config.yaml so the Mesh-tab sliders survive every session)."""
    cfg = get_config()
    m = cfg.get("mesh", {})
    return {
        "n_radial":        m.get("n_radial", 10),
        "n_angular":       m.get("n_angular", 64),
        "n_angular_slots": m.get("n_angular_slots", 8),
        # FEM mesh settings (Mesh tab) — same defaults as the build2d endpoint
        "mesh_size_mm":     m.get("mesh_size_mm", 4.0),
        "min_size_mm":      m.get("min_size_mm", 0.3),
        "outer_air_factor": m.get("outer_air_factor", 1.3),
        "gap_layers":       m.get("gap_layers", 1.0),
        "normal_deviation": m.get("normal_deviation", 6.0),
        "n_sectors":        m.get("n_sectors", 4),
    }


@app.get("/api/mesh/presets")
def get_mesh_presets():
    """The two mesh / solve presets resolved for the machine that is open (owner 2026-11-17): the numbers the Mesh panel,
    the Simulation panel and the optimisation panels fill in one click.  Read-only; the values come from
    ``config/mesh_presets.yaml`` (``mesh_presets.py``).  A preset that cannot be resolved for this machine carries
    ``error`` instead of values (never a default)."""
    from motor_ai_sim import mesh_presets as _MP
    geometry = dict(get_config().get("geometry") or {})
    try:
        doc = _MP.load()
    except _MP.PresetError as exc:                       # the file is missing / broken: say so, not a bare 500
        raise HTTPException(status_code=503, detail=str(exc))
    out = []
    for name in _MP.names():
        try:
            res = _MP.resolve(name, geometry)
            row = {"name": name, "label": res["label"], "values": res["values"], "sources": res["sources"], "h0": res["h0"]}
            if name == "simulation":
                row["cogging_steps_per_period"] = _MP.steps_for(name, geometry, cogging=True)
        except _MP.PresetError as exc:
            row = {"name": name, "label": doc["presets"][name]["label"], "error": str(exc)}
        out.append(row)
    return {"version": int(doc["version"]), "policy": doc.get("policy"), "presets": out}


@app.patch("/api/mesh/config")
def update_mesh_config(patch: MeshConfigPatch):
    """Persist mesh parameters into motor_config.yaml (adds keys if missing), so
    they are permanent and used by every consumer — not just the browser."""
    import yaml as _yaml
    updates = {k: v for k, v in patch.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    def _with_mesh(content: str) -> str:
        config = _yaml.safe_load(content) or {}
        # GUARD: a writer that empties the file before it fills it can be caught
        # half way, and an EMPTY config is what this reads then.  Writing that back
        # would nuke geometry/simulation/winding (data loss).  Never persist a
        # config that lost its core sections — bail instead.
        if "geometry" not in config:
            raise HTTPException(status_code=503,
                detail="config read incomplete (concurrent write) — mesh not saved, retry")
        config.setdefault("mesh", {}).update(updates)
        return _yaml.dump(config, allow_unicode=True, default_flow_style=False, sort_keys=False)
    try:
        edit_config_text(_with_mesh, _config_path())
        clear_config_cache()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"failed to write mesh config: {e}")
    return {"status": "ok", "updated": updates}


def main():
    import uvicorn
    uvicorn.run("motor_ai_sim.api:app", host="0.0.0.0", port=8000, reload=True)


if __name__ == "__main__":
    main()
