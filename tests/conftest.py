"""Test session isolation — the suite must never touch the loaded machine.

Most of these tests drive the REAL API (``client.put("/api/geometry", ...)``,
``POST /api/presets``), and those endpoints write ``config/motor_config.yaml``
and ``config/motor_presets.json`` — the two files that decide which motor the
user has open.  On 2026-08-06 a test run replaced a live 150 mm CIANO28 with the
30 mm fixture mid-session, and the next save stored the fixture under the user's
motor name; the day's optimization was recovered from a stale copy.

So before ``motor_ai_sim`` is imported at all, both stores are redirected to
throwaway copies inside the pytest tmp area.  The copies start as the real
files, so tests that expect a sane starting machine still get one — they just
cannot write back.  ``MOTOR_AI_SIM_CONFIG`` / ``MOTOR_AI_SIM_PRESETS`` are read
once at import time by ``config.py`` and ``routes/presets.py``, which is why
this happens here and not in a fixture.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_REAL_CONFIG = _ROOT / "config" / "motor_config.yaml"
_REAL_PRESETS = _ROOT / "config" / "motor_presets.json"

_SANDBOX = Path(tempfile.mkdtemp(prefix="motor_ai_sim_tests_"))


def _zero_the_sleeve(path: Path) -> None:
    """Sandbox only: force ``geometry.sleeve_thickness`` to 0.

    Fixtures across the suite pin their machine field by field but do NOT list
    every geometry key; ``CadQueryMotor._map_api_to_cadquery`` fills the gaps
    from the LOADED config, so an unpinned key is silently the user's.  That is
    the F2 leak the physics-regression docstring tells at length — and on
    2026-09-04 it bit through a key no fixture had ever heard of: the live
    machine grew ``sleeve_thickness: 1`` (in a 1.6 mm gap, legal there), and
    every fixture running a 0.2 / 0.65 mm air gap inherited a retaining ring
    thicker than its own gap.  ~19 tests went red at once — geometry validation
    refusing designs that are fine, and the d-axis calibration finding no psi
    maximum in a machine whose rotor reaches the stator.

    Pinning the key in each fixture would fix today's break and buy nothing:
    the NEXT geometry key the product grows would leak exactly the same way.
    Zeroing it once, here, makes "no sleeve" the sandbox default for the whole
    suite, so a fixture that wants a ring has to ASK for one — tests/test_sleeve.py
    passes ``sleeve_thickness=`` explicitly on every sleeved case (and asserts
    that omitting it builds no ring), which is exactly that opt-in.

    WIRE_PARALLEL, the same leak one key over (2026-09-09).  The live machine
    grew ``wire_parallel: 4`` beside ``num_wires_per_slot: 24``, which is a legal
    winding — four strands in hand, six turns.  Every fixture that pins its turn
    count but not its strand count then inherited the 4: the 30 mm fixture winds
    6 wires per slot, 6 is not divisible by 4, and ``wire_parallel_from_geo``
    refuses by design ("1.5 turns per coil is not a winding").  The whole thermal
    suite, the report suite and everything downstream of ``store_em_run`` errored
    out before solving anything.  ``tests/test_physics_regression.py`` pinned the
    key in ITS OWN dict after the same thing happened on 2026-09-03; pinning it
    fixture by fixture fixes today's break and buys nothing, so — exactly like
    the sleeve above — "one wire in hand" becomes the sandbox default and a
    fixture that wants strands in hand asks for them (tests/test_wire_parallel.py
    passes ``wire_parallel=`` on every case, and asserts that ``GEO_30MM`` alone
    reads as 1).

    Line-level on purpose: a yaml round-trip would rewrite the sandbox copy and
    throw away the comments and ordering that some tests read the file for.
    """
    try:
        txt = path.read_text(encoding="utf-8")
    except Exception:
        return
    # Only a scalar `<key>: <number>` — never the geometry_schema block, where
    # the same names introduce nested min/max mappings.
    n_tot = 0
    for key, value in (("sleeve_thickness", "0"), ("wire_parallel", "1")):
        txt, n = re.subn(r"(?m)^(\s*%s:[ \t]*)[-+0-9.eE]+[ \t]*$" % key,
                         r"\g<1>" + value, txt, count=1)
        n_tot += n
    if n_tot:
        path.write_text(txt, encoding="utf-8")


for _env, _real, _name in (("MOTOR_AI_SIM_CONFIG", _REAL_CONFIG, "motor_config.yaml"),
                           ("MOTOR_AI_SIM_PRESETS", _REAL_PRESETS, "motor_presets.json")):
    if os.environ.get(_env):
        continue                      # an explicit override wins (CI, debugging)
    _copy = _SANDBOX / _name
    if _real.exists():
        shutil.copy2(_real, _copy)
        if _env == "MOTOR_AI_SIM_CONFIG":
            _zero_the_sleeve(_copy)
    os.environ[_env] = str(_copy)

# ── sign-up acceptance of the Terms of Use (owner 2026-10-27) ────────────────
# A NEW account needs the ticked terms box (422 ``terms_required``, legal_texts.py).  The many suites that merely create an account by
# POST /api/auth/register | /google do not test that, so the suite runs with the requirement off; tests/test_legal_texts.py and the
# sign-up cases of tests/test_mcp_signup.py switch it on again (monkeypatch.delenv).  Production never sets the variable.
os.environ.setdefault("TERMS_ACCEPTANCE_DISABLED", "1")

# ── who may START a calculation (owner 2026-11-04, auth.SOLVE_ADMIN_ONLY) ─────
# Production: ON by default (only an admin starts a simulation).  The many suites that run a solve, queue a job or call a solve route
# as an ordinary account are about the solver, the queue or the roles, not about this rule, so the suite runs with it OFF (= the
# behaviour before the rule); tests/test_solve_admin_only.py switches it on again and pins both states.
os.environ.setdefault("MOTRES_SOLVE_ADMIN_ONLY", "0")

# ── no geometry build behind the tests' back ─────────────────────────────────
# The application builds the loaded machine's viewer meshes in a thread 5 s after start; in a test run that is a CAD build nobody
# asked for, in the middle of collecting the test files.  tests/test_geometry_warmup_imports.py checks what the warm-up relies on.
os.environ.setdefault("SB_NO_MESH_WARMUP", "1")

# ── presets of the CLOSED motors (owner 2026-10-19) ──────────────────────────
# The presets of the closed motors (my_40mm_last, ...) live only in the private data repository
# (config/motor_presets_closed.json of the checkout MOTOR_AI_SIM_PRIVATE_DATA points at).  With that checkout present the
# sandbox copy of the preset store gets them back, so the tests that drive the app on those presets run as before; without
# it they are absent and the tests that need them skip (tests/private_fixtures.py).
_PRIV = os.environ.get("MOTOR_AI_SIM_PRIVATE_DATA", "").strip()
if _PRIV and "MOTOR_AI_SIM_PRESETS" in os.environ and os.environ["MOTOR_AI_SIM_PRESETS"] == str(_SANDBOX / "motor_presets.json"):
    _closed = Path(_PRIV).expanduser() / "config" / "motor_presets_closed.json"
    if _closed.is_file():
        import json as _json
        _p = _SANDBOX / "motor_presets.json"
        _d = _json.loads(_p.read_text(encoding="utf-8")) if _p.is_file() else {}
        _d.update(_json.loads(_closed.read_text(encoding="utf-8")))
        _p.write_text(_json.dumps(_d, indent=2, ensure_ascii=False), encoding="utf-8")

# ── the READ-ONLY libraries (migration Stage 2) ──────────────────────────────
# Materials, bearings and the fusion map are ONE machine-wide answer that every
# workspace quotes and no workspace may edit, so Stage 2 gives them to the
# ``shared/`` layer — and with multi-user off ``workspace.shared_root()`` is the
# folder the config path names, which in here is this sandbox.  Both library
# loaders fall back to the repo copy when the shared folder has none, so the
# suite was never going to lose them; putting the copies here anyway means the
# sandbox is a COMPLETE little installation rather than one that happens to
# work by fallback, and it is the shape the server will actually run in.
#
# COPIES, not the originals: the "never reach the live machine" guarantee is
# that nothing under this tree is a path into ``config/``.  They are read-only
# in practice (no route writes them; admin material edits go to Firestore
# through ``materials_store``), so a copy costs a few hundred kilobytes once.
for _lib in ("materials_library.yaml", "bearings_library.yaml",
             "fusion_param_map.yaml", "end_effect_passports.json",
             "end_effect_3d.json"):
    _src = _ROOT / "config" / _lib
    if _src.is_file() and not (_SANDBOX / _lib).exists():
        shutil.copy2(_src, _SANDBOX / _lib)

import pytest                                             # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _assert_the_live_config_is_untouched():
    """Fail the session if a test wrote the user's config anyway — a redirect
    that quietly stops working is worse than none."""
    before = _REAL_CONFIG.read_bytes() if _REAL_CONFIG.exists() else None
    yield
    after = _REAL_CONFIG.read_bytes() if _REAL_CONFIG.exists() else None
    assert before == after, (
        "config/motor_config.yaml changed during the test session — either a "
        "test bypassed MOTOR_AI_SIM_CONFIG and wrote the machine the user has "
        "loaded, or something OUTSIDE the suite (the running backend, a PATCH "
        "from the UI) edited it while the run was in flight.  Both are worth "
        "knowing; check the audit trail in logs/geometry_audit.jsonl and rerun "
        "with the app idle before treating it as a test bug.")


def _lazy_resolver_modules() -> dict:
    """``{module name: set of its current global names}`` for every imported
    ``motor_ai_sim`` module that serves some of its constants from a module-level
    ``__getattr__`` (sixteen route/service modules: ``_PRESETS_PATH``,
    ``_CATALOG_PATH``, ``_CONFIG_PATH``, ``_DIES_DIR`` ...)."""
    import sys
    out = {}
    for _n, _m in list(sys.modules.items()):
        if _n.startswith("motor_ai_sim") and _m is not None                 and callable(getattr(_m, "__dict__", {}).get("__getattr__")):
            out[_n] = set(vars(_m))
    return out


def _drop_stale_lazy_overrides(before: dict) -> None:
    """Remove every name added to such a module since ``before`` that the module's
    own resolver can also serve."""
    import sys
    for _n, _names in before.items():
        _m = sys.modules.get(_n)
        if _m is None:
            continue
        for _k in set(vars(_m)) - _names:
            if not _k.startswith("_"):
                continue
            try:
                _m.__getattr__(_k)            # served by the lazy resolver too
            except Exception:                                 # noqa: BLE001
                continue
            vars(_m).pop(_k, None)


@pytest.fixture(autouse=True)
def _no_real_translation_keys(monkeypatch):
    """The production translation calls Anthropic by default (2026-10-31) and the owner's PC has the corporate
    ``ANTHROPIC_API_KEY`` in its user environment: no test may reach the real API through it.  Tests that need a key set it."""
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def _undo_stale_lazy_path_overrides():
    """``monkeypatch.setattr(routes.presets, "_PRESETS_PATH", x)`` must not outlive
    the test (2026-10-10).

    Those constants are NOT in the module's ``__dict__``: the module-level
    ``__getattr__`` resolves them per call against the caller's workspace.  When a
    test monkeypatches one, pytest records the value the resolver served as the
    "old" one and, on undo, writes THAT back as a real attribute -- which from
    then on wins over the resolver for the rest of the session.  The next module
    that expects per-workspace resolution (tests/test_user_load_granted_motor.py)
    silently read the sandbox's shared presets instead and failed with a 403 on a
    motor it never owned, only in a long run.  Here every such name a test adds is
    removed again after the test (our teardown runs after monkeypatch's: an
    autouse fixture is set up first).  Module-scoped patches
    (``pytest.MonkeyPatch()`` in a module fixture) are handled by the module-level
    fixture below.
    """
    before = _lazy_resolver_modules()
    yield
    _drop_stale_lazy_overrides(before)


@pytest.fixture(autouse=True, scope="module")
def _restore_the_sandbox_machine_after_each_module():
    """Every module leaves the sandbox machine as it found it (2026-10-10).

    The sandbox ``motor_config.yaml`` is ONE file for the whole session, and a
    number of modules really write it (``PUT /api/geometry``, ``POST
    /api/presets/{id}/apply``, the Fusion import).  A module that did not put the
    file back handed the next one a different machine: tests/test_presets_apply_
    geometry_validation.py applies a 30 mm preset and stopped there, after which
    every stubbed-solve module that follows (test_run_ledger*, test_tdm_default,
    ...) was refused by the geometry guard — red only in a long run, green alone.
    tests/test_api.py already restored its own copy; this makes it the rule.

    Restoring the FILE is not restoring the MACHINE: the geometry service keeps
    the last PUT in memory, so the caches are dropped and the machine re-read.
    That holds for a module that put its file back itself as well (2026-12-26:
    tests/test_winding_connection_slots.py left a 48-slot machine in memory and
    the stator modes of the next module were solved on it).
    """
    from motor_ai_sim.config import DEFAULT_CONFIG_PATH as _cfg_path

    def _in_memory():                                       # never imports the service: some modules count imports
        gs = sys.modules.get("motor_ai_sim.services.geometry_service")
        return gs._geom_get() if gs is not None else None

    machine = _in_memory()
    backup = _cfg_path.read_bytes() if _cfg_path.exists() else None
    lazy_before = _lazy_resolver_modules()
    yield
    _drop_stale_lazy_overrides(lazy_before)
    try:
        written = backup is not None and _cfg_path.exists() and _cfg_path.read_bytes() != backup
        if written:
            _cfg_path.write_bytes(backup)
        if written or _in_memory() is not machine:
            from motor_ai_sim.config import clear_config_cache
            clear_config_cache()
            from motor_ai_sim.services import geometry_service as _gs
            _gs.invalidate_mesh_cache()
            _gs.get_current_geometry(reload=True)
    except Exception:                                       # noqa: BLE001
        pass


@pytest.fixture(autouse=True)
def _clear_run_history():
    """Empty every ``motor_ai_sim.run_history`` kind before each test (2026-09-22).

    ``run_history`` is a NEW persistent layer ("don't recompute an identical
    request") that survives across requests — and, in this suite, across
    TEST FUNCTIONS too, because the sandbox config directory this file
    redirects to is the same for the whole session while ``run_history``
    stores its files on disk under it.  A great many existing tests
    (``tests/test_coupled*.py``, and others as more solve kinds are wired
    in) post the textually IDENTICAL request body through a shared fixture,
    relying on each test's OWN monkeypatched solver to answer differently —
    exactly the situation persistent history exists to short-circuit for a
    REAL caller.  Cleared here, once, for every kind, rather than in each
    affected test file, so a new kind being wired into ``run_history`` can
    never silently reintroduce this same class of cross-test collision.

    Cheap: each kind's index is a small JSON file, and there are a handful
    of kinds.  Failures are swallowed — a workspace this test has not
    touched yet has no ``.run_history`` directory at all, which is not an
    error.
    """
    try:
        from motor_ai_sim import run_history as _rh
        for _kind in _rh.known_kinds():
            _h = _rh.history_for(_kind)
            for _row in _h.list():
                _h.delete(_row["key"])
    except Exception:                                       # noqa: BLE001
        pass
    yield



@pytest.fixture(autouse=True)
def _no_dns_in_tests(monkeypatch):
    """Sign-up / reset check that the e-mail domain exists (email_domain.py).  The suite must never wait for a real resolver or
    depend on the network: every domain "exists" unless a test sets its own resolver (tests/test_email_domain.py)."""
    try:
        from motor_ai_sim import email_domain as _ed
        monkeypatch.setattr(_ed, "_exists", lambda domain, timeout: "yes")
        _ed.clear_cache()
    except Exception:                                       # noqa: BLE001
        pass
    yield


@pytest.fixture(autouse=True)
def _no_network_in_verification_tests(monkeypatch):
    """Applicant verification (motor_ai_sim.verification) talks to registries and company websites.  No test may reach the
    network or start a background thread: the HTTP client is replaced by an offline one (every request is an error = "unknown"),
    the MX lookup answers "could not tell", and the checks run inline.  tests/test_verification_*.py install their own fakes."""
    try:
        from motor_ai_sim.verification import net as _vnet
        from motor_ai_sim.verification import service as _vsvc
        from motor_ai_sim.verification.net import HttpResult as _HR

        class _Offline:
            def get(self, url, **kw):
                return _HR(url, 0, error="offline (tests)")

            post_json = get

        before = _vnet.get_http()
        _vnet.set_http(_Offline())
        _vnet.set_mx(lambda d: None)
        monkeypatch.setattr(_vsvc, "BACKGROUND", False)
        _vsvc._CACHE.clear()
    except Exception:                                       # noqa: BLE001
        before = None
    yield
    try:
        if before is not None:
            _vnet.set_http(before)
        _vnet.set_mx(None)
    except Exception:                                       # noqa: BLE001
        pass


# ── a missing PRIVATE file is a skip, not a failure (owner 2026-10-19) ────────────────────────────────────────────
# The 3-D reference files and the data of the closed motors live only in the private repository.  Without a checkout
# (MOTOR_AI_SIM_PRIVATE_DATA unset) a test that reaches for one of them skips with the path.  With a checkout configured
# a missing file is a real failure and is NOT converted.
_PRIVATE_PATH_MARKERS = (
    "cad/reference", "tests/fixtures/server_bom", "tests/fixtures/cad_bom_dump", "docs/data/passport_",
    "docs/data/propeller_s1_", "docs/data/shaft_ss420", "config/passports", "config/passport_specs",
    "config/propeller_s1", "scripts/gap_layers_study/inputs", "motor_presets_closed",
)


def _private_missing_skip(outcome):
    exc = outcome.excinfo
    if not exc or not issubclass(exc[0], FileNotFoundError):
        return
    if os.environ.get("MOTOR_AI_SIM_PRIVATE_DATA", "").strip():
        return
    text = (str(exc[1]) + " " + str(getattr(exc[1], "filename", "") or "")).replace("\\", "/")
    if any(m in text for m in _PRIVATE_PATH_MARKERS):
        outcome.force_exception(pytest.skip.Exception(
            "needs the private data repository (set MOTOR_AI_SIM_PRIVATE_DATA to a checkout of "
            "eMotres/motor-ai-sim-private): " + text[:200]))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    outcome = yield
    _private_missing_skip(outcome)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    outcome = yield
    _private_missing_skip(outcome)
