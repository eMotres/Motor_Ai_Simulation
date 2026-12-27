# Deploy — motor_ai_sim engineering portal

Target: **Hetzner AX42** (Ryzen 7 PRO 8700GE, 8 c / 16 t, 64 GB, 2 × 512 GB
NVMe), Ubuntu 24.04, Docker. One node, two containers plus a one-shot:

| service | what it is |
|---|---|
| `api` | FastAPI + the FEM solver, `:8001`, non-root (`motres`, uid 10001) |
| `web` | the built frontend behind nginx, which also proxies `/api` — one origin, no CORS |
| `motres-seed` | a one-shot that builds the three-layer state tree from a copy of `config/` |

The bare-metal alternative (systemd units, no Docker) is in
[`systemd/`](systemd/) and is documented at the bottom.

---

## The state tree

```
/srv/motres/
  shared/        materials_library.yaml  bearings_library.yaml
                 fusion_param_map.yaml   motor_presets.json
                 dies/<die>/die.yaml  <cfg>.yaml       READ-ONLY to the app
  published/<ws_id>/<die>/…                            community layer
  workspaces/<ws_id>/  motor_config.yaml  .last_*  .duty_results.json
                       dies/<die>/runs/…              per-account overlay
  identity/      users.json  .auth_secret  .sessions.json
  logs/          api.log (the app's own rotation, under journald)
```

`shared` is mounted **read-only** in the API container. That is not belt and
braces: if the overlay direction is ever wrong, the failure has to be a visible
`EROFS` in a log and not a customer's solve quietly rewriting the vendor
catalog.

```bash
sudo mkdir -p /srv/motres/{shared,published,workspaces,identity,logs}
sudo chown -R 10001:10001 /srv/motres      # the image's `motres` user
```

### The identity trap

`users.json`, `.auth_secret` and `.sessions.json` are **not** workspace-scoped
and never should be. They resolve from the folder of `MOTOR_AI_SIM_CONFIG`.
Pointing the process config at `/srv/motres/identity/motor_config.yaml` is what
puts the identity layer where the backup set expects it — get this wrong and the
accounts land inside somebody's workspace, where the next `rm -rf` of a stale
workspace takes every login with it.

---

## The env contract

Two files, deliberately different in kind:

| file | when | mode | holds |
|---|---|---|---|
| `/etc/motres/api.env` | **runtime** — `env_file:` / `EnvironmentFile=` | `root:root 0600` | everything below |
| `deploy/.env` | **build** — compose interpolation only | `0640` | `GOOGLE_CLIENT_ID`, `ADMIN_EMAILS`, `SEED_SRC`, `JOBS_STATUS_DIR` (optional) |

The frontend bakes `VITE_GOOGLE_CLIENT_ID` into its bundle, so that value has to
exist at `docker build` time and cannot come from the runtime file. An OAuth
client id is public by design (the browser sends it) — which is why this split
is safe, and why the client id is the only thing in both.

Template with the full rationale: [`scripts/api.env.example`](../scripts/api.env.example).
The same file, same variable names, is what `scripts/start_api.cmd` reads on the
Windows workstation, so a value proven there is the value that ships.

| variable | default | what it decides |
|---|---|---|
| `WORKSPACES_ROOT` | *(unset)* | **the master switch.** Unset = single-user: every path is the process config directory, exactly as before the migration. Set = per-account workspaces. |
| `PUBLISHED_ROOT` | `<WORKSPACES_ROOT>/../published` | the community layer |
| `SHARED_ROOT` | *(process config dir)* | the read-only catalog + libraries |
| `MOTOR_AI_SIM_CONFIG` | repo `config/motor_config.yaml` | the process workspace **and the identity layer** — see the trap above |
| `QUEUE_WORKERS` | `2` | concurrent solves, per compute process (stage 2: the **worker** container; the API colours run no job). Physical cores / 4 (§2.4): **2** on an AX42, 4 on an AX102. Measured: a pool of 10 pinned workers stretched a 60 s eval to a 231 s median. |
| `MOTRES_FIELD3D_MAX_GB` | `24` | memory of one 3-D field run, GB; read by the worker. An estimate above it is refused before the start. Each process of the run gets an equal share as a hard limit of its own (with two side by side and the one that started them 3 × 8 GB), so together they never hold more. One 3-D run at a time on the server, the next one waits in the queue; the value must stay below the worker's `mem_limit` (36 GB) with room for the other work. Measured 3.8 to 8.5 GB for motors of 40 and 200 mm with two threads. `MOTRES_FIELD3D_THREADS` (`2`): more threads are more processes with a smaller share each. `MOTRES_FIELD3D_MAX_HOURS` (`24`) goes with it |
| `MOTRES_ROLE` | `all` | **set by `docker-compose.yml`, never in `api.env`.** `all` = one process does everything (workstation, BYO install, tests); `api` = the web-facing blue/green instances, which refuse to run a queued computation; `worker` = the compute process. See [Stage 2](#stage-2-two-api-colours-and-a-compute-worker). |
| `AUTH_SECRET` | *generated* | HS256 session key. **Set it explicitly.** Losing the generated file signs every account out permanently and `users.py` refuses by design to mint a replacement. `openssl rand -hex 32` |
| `GOOGLE_CLIENT_ID` | *(empty)* | Google sign-in. Must equal the frontend's `VITE_GOOGLE_CLIENT_ID`, and the production origin must be listed under *Authorized JavaScript origins* in the Google console **before** cutover. |
| `ADMIN_EMAILS` | — | comma-separated, always admin, overrides `users.json` |
| `AUTH_ENFORCE` | `1` in the image | `1` = real tiers; `0` = everyone is admin (dev only) |
| `MOTRES_SOLVE_ADMIN_ONLY` | `1` (closed) | **who may START a calculation** (owner 2026-11-04). `1` (default) = only an admin starts a simulation: every solve route (EM / thermal / mechanical / coupled / kernel / cogging / PWM + Ld-Lq probe / controller solve / own-compute submit / the Tests "Compute it" / the System graph run / the MCP `simulate` tool) answers a non-admin `403 solve.admin_only` "Simulations are run by MOTRES for now."; reads of stored results stay open. `0` / `false` / `no` / `off` = every route is back at the tier it had before the rule. Read per call; a restart of the API and the worker is all it takes. See `docs/SOLVE_ADMIN_ONLY_2026-11-04.md`. |
| `PUBLIC_EXHIBIT` | `1` | `1` = the anonymous public exhibit (tree + geometry + report of the passported dies) — the workstation default. **`0` on any internet-facing host**: no credentials ⇒ 401 on every `/api` route but `/api/health`, `/api/me` (anonymous shape, so the SPA renders its login screen) and `/api/auth/login|google|logout`. Registered accounts are unaffected — grants still decide what each sees. |
| `CATALOG_GRANT_ALL_REGISTERED` | *(unset)* | **leave it unset on this server.** Unset = a registered account sees exactly the dies it was granted, plus whatever anyone has published; `1` = every signed-in account sees the whole shared catalog. The grant posture below says why. |
| `ALLOWED_ORIGINS` | *(empty)* | extra CORS origins. Only needed if the frontend is served from a **different** origin than the API; the same-origin nginx default needs nothing. |
| `PUBLIC_BASE_URL` | `https://aerostator.com` | public origin of the app: OAuth issuer and the MCP resource `<origin>/mcp` (docs/MCP_2026-09-28.md). |
| `OIDC_ENABLED` | *(unset = off)* | one sign-in for our own applications (OpenID Connect, [docs/OPENID_CONNECT.md](../docs/OPENID_CONNECT.md)). Off = `/.well-known/openid-configuration` answers the plain OAuth metadata, as before, and every client below is unknown. |
| `OIDC_COOKIE` | *(unset = off)* | the cookie that lets a person already signed in to AeroStator go on without signing in again |
| `OIDC_CLIENTS` | *(empty)* | which applications are on: a comma-separated part of `chat,shop,erp` |
| `OIDC_CLIENT_CHAT_SECRET_SHA256`, `…_SHOP_…`, `…_ERP_…` | *(empty)* | SHA-256 of the application's secret (never the secret itself); without it the application stays off |
| `OIDC_KEYS_FILE` | `oidc_keys.json` beside `users.json` | the signing keys, made by the server at the first use (0600) |
| `MOTRES_CHAT_CALLS_SECRET` | *(unset = off)* | the secret (32 characters or more) with which the chat server signs its requests ([docs/CHAT_PROJECT_FILES.md](../docs/CHAT_PROJECT_FILES.md), [docs/OPENID_CONNECT.md](../docs/OPENID_CONNECT.md), [docs/CHAT_LETTERS.md](../docs/CHAT_LETTERS.md)); its own, used for nothing else. Unset = `/api/integrations/chat/*` is a 404 |
| `ANTHROPIC_API_KEY` | *(empty)* | in-app support assistant; empty = a flagged mock reply |
| `DUTY_CYCLE_ENABLED` | *(unset = off)* | the duty cycle inside the coupled loop — see below |

### The duty cycle is behind a flag (2026-09-17)

Owner's decision on 2026-09-17: *«let's drop the duty cycle from Thermal for
now, keep just the standard coupling»* — for now the Thermal tab shows the cooling
and the coupled EM↔thermal loop and nothing about S2/S3 cycles. It is a *for
now*, so nothing was deleted: the whole feature sits behind two flags that are
**off by default**. The backend's is `DUTY_CYCLE_ENABLED` (this table); with it
off `POST /api/coupled/run` runs the **standard** loop for every duty — a stored
S2/S3 block is read as the continuous point it was read as before cycles existed,
the temperatures iterate to their fixed point, no allowable ED is searched, no
`duty_cycle` sub-block is written into the answer and no cycle record is filed.
The frontend's is the build-time `VITE_DUTY_CYCLE`; with it off the Thermal tab
does not render the Duty cycle block at all, the family catalog shows no S1/S3
chip, and a coupled answer prints no ED term in its summary line, its run notice
or its tooltip. Set either to `1` to bring that half back — and set both to get
the behaviour of 2026-09-16. What the flags deliberately do **not** touch: the
standalone `POST /api/thermal/duty_cycle` tool (that is how a cycle is still
asked about), the heat paths and the `robotics` cooling mode (a different feature
that merely arrived in the same week), and every duty-cycle record already filed
— the report prints its cycle section when a record exists, so stored answers
stay readable. Tests pin both sides: `tests/test_coupled_duty_cycle.py`,
`tests/test_coupled_impulse_duty.py`, `web/src/lib/__tests__/dutyCycleFlag.test.mjs`.

### The grant posture — who sees which motors

Three switches decide it, and on this host they are set like this:

| switch | here | what it means |
|---|---|---|
| `PUBLIC_EXHIBIT` | `0` | no anonymous audience at all — 401 before any route runs |
| `CATALOG_GRANT_ALL_REGISTERED` | **unset** | a registered account sees **only** its granted dies + the published layer |
| `ADMIN_EMAILS` | the owner | admins bypass grants entirely and see the whole catalog |

So a brand-new account — invited, or an unknown Google address that signed in by
itself — starts at tier `free` with **nothing granted**, and its
`/api/family/tree` is empty with a one-line note until a human picks its motors
(`PUT /api/admin/users/{email}/motors`, or the `motors` field of an invite).
Hiding is not cosmetic: every die-scoped route (`payload`, `datasheet`,
`report`, `context`, duty save, stored fields) answers **404** on a die the
account was not granted — 404 and never 403, so an ungranted motor cannot be
told apart from one that does not exist.

Turning `CATALOG_GRANT_ALL_REGISTERED=1` on would open the *vendor's whole
catalog* — every die under `shared/`, including designs that are somebody's
paid work — to anyone who can complete a Google sign-in. There is no
self-service tier check in front of it. Set it only on a demo host whose
`shared/` holds demo dies.

### Invites — how an external user gets in

No e-mail leaves this server (Hetzner blocks outbound 25/465), so the admin is
the messenger. One call creates the row, the tier, the grants **and the seeded
workspace**:

```bash
curl -s -X POST https://aerostator.com/api/admin/invite \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"email":"someone@example.com","tier":"free",
       "motors":["CIANO28 150_35"],"note":"Ø150 evaluation"}'
```

`motors` is a list of die names, or `"all"`. Then tell the person to open
`https://aerostator.com` and sign in with Google — the address must be the one they
sign in with. `GET /api/admin/invites` lists the invites with an `accepted` flag
(has that account ever actually signed in), and `DELETE /api/admin/invites/{email}`
withdraws one: the registry row goes and every session of it is revoked, while
the **workspace directory is left alone** and its path is in the answer — a
person's saved work is not collateral of an admin tidying a list.

An admin token for these calls is minted on the server, never pasted from a
browser:

```bash
bash deploy/bluegreen.sh exec api python -m motor_ai_sim.server_token '<admin email>'
```

It prints the token, and the id of its session on the error output. The token
holds for 60 minutes (`--minutes`, 24 hours at most). The idle rule of sessions
holds too: 30 minutes without a writing request or a computation of the account
end it, and reading alone does not keep it open. It stands in Admin > Sessions, where it can be ended;
`--end <session id>` ends it from the shell. In a Python script on the server:
`from motor_ai_sim.server_token import open_token` and `open_token(email)`.

`MOTRES_TOKEN_NEEDS_SESSION=on` refuses every token without a session (reason
`no_session`), so what `users.issue_token(email)` alone gives stops working. Off
by default. Before it is switched on, Admin > Sessions must show no more
`sidless` events with the reason `no_session_id`.

Sign-in itself provisions: `routes/auth_local._start_session` calls
`workspace.provision(email)`, so the account's `<WORKSPACES_ROOT>/<ws_id>/`
exists and holds a `motor_config.yaml` seeded from `shared/` before the first
`/api/config` arrives.

### Stage 2: two API colours and a compute worker

Since 2026-10-18 the node runs **four** services from one image and one `docker-compose.yml`:

| service | role | restarted | fences (AX42) |
|---|---|---|---|
| `web` | nginx: pages + reverse proxy | only when its nginx setup changed | cpuset 12-13, 1 cpu, 256 MB |
| `api-blue` / `api-green` | `MOTRES_ROLE=api`: accounts, admin, catalog, production, support, OAuth | **blue-green**: the idle colour is started, warmed, nginx switched, the old colour drained and stopped - nobody waits, nobody sees a 502 | cpuset 12-15, 3 cpus, 5 GB each (both exist only during a switch) |
| `worker` | `MOTRES_ROLE=worker`: the job queue, FEM solves, optimizer campaigns, the live workbench, `/mcp` | **only when idle** (drain, wait, restart), and only when its own code changed | cpuset 0-11, 12 cpus, 36 GB |

Which paths go to the worker is one table, `motor_ai_sim/roles.py`, mirrored in `nginx.conf` (a test fails if they drift).
**Operate it through the scripts, not by hand** - a bare `docker compose up -d` starts only `web`:

```bash
bash deploy/bluegreen.sh state                     # live colour, images, health of both colours and the worker
bash deploy/deploy_module.sh <SHA> <PREV> <web|api|webapi|worker|back|full> [MODULES]
python deploy/plan_deploy.py <PREV> <SHA> [<WORKER_PREV>]   # prints "<MODE> <MODULES>"
bash deploy/bluegreen.sh rollback                  # nginx back to the previous colour (instant while it still runs)
bash deploy/bluegreen.sh exec api python -m motor_ai_sim.retention     # run something in the live API container
bash deploy/bluegreen.sh exec worker python -m motor_ai_sim.worker state   # the worker's state (JSON)
```

The one-time move from the single `api` service is `deploy/cutover_stage2.sh` (`--check` is read-only and ends with a GO / FIX list; run `--go` and every `deploy_module.sh` detached: `setsid nohup bash ... > /root/x.log 2>&1 < /dev/null &`, then `tail -f` the log). Everything - the single-instance audit, the
resource budget, the cutover runbook, the risks - is in [`docs/DEPLOY_STAGE2.md`](../docs/DEPLOY_STAGE2.md).

### Queue class by tier

`jobs.priority_for(kind, tier)` is applied in `jobs.make_record`, the one funnel
every submission passes through: a `free` account's optimizer run is a
`CAMPAIGN` and everything else it submits is at best a `DUTY`; `pro` / `team` /
`admin` keep the class the route asked for, `INTERACTIVE` included. It never
promotes, and an unknown tier (a CLI run, a direct call) is left alone. The
effect is ordering, never refusal: an evaluation account's transient still runs,
it just runs after the paying user's.

The API refuses to boot, or warns, on three of these at startup —
`src/motor_ai_sim/startup_checks.py`:

* **fatal** — two dies under any layer differing only by case. On NTFS they were
  one folder; on ext4 they are two dies that intermittently answer with each
  other's geometry, and there is no correct fallback.
  Check before the transfer: `python scripts/check_case_collisions.py config/dies`
* **warn** — `AUTH_SECRET` implicit while `WORKSPACES_ROOT` is set.
* **warn** — `reportlab` / `python-docx` missing.

---

## First deploy on the AX42

**0. Provision.** Ubuntu 24.04, ext4 on the NVMe mirror, `ufw` 22/80/443,
unattended-upgrades, a non-root admin user, Docker from the official repo.

**1. Transfer the catalog, bytes intact.**

```bash
# on the Windows box (a COPY of config/, never the live one)
python scripts/catalog_manifest.py config/dies -o before.json
python scripts/check_case_collisions.py config/dies        # must exit 0
tar -cf config-copy.tar config/                            # tar, NOT zip
```

`tar`/`rsync` and **not** a tool that NFD-normalises (macOS `zip`, some SMB
paths): real die folders are called `100 mm · 24s-28p mid-torque`, and a
decomposed copy is a *different directory* with a listing that still looks
right.

```bash
# on the server, after unpacking to /srv/motres/seed-src
python scripts/catalog_manifest.py /srv/motres/seed-src/dies -o after.json
python scripts/catalog_manifest.py --compare before.json after.json   # exit 0
```

**2. Secrets.**

```bash
sudo install -d -m 700 /etc/motres
sudo install -m 600 scripts/api.env.example /etc/motres/api.env
sudo editor /etc/motres/api.env        # AUTH_SECRET, GOOGLE_CLIENT_ID, the roots
cp .env.example deploy/.env            # GOOGLE_CLIENT_ID, ADMIN_EMAILS, SEED_SRC
```

Carry the **existing** `config/.auth_secret` across, or set `AUTH_SECRET` to its
contents. Either works; neither is optional — skipping both signs the owner and
every invited account out, irreversibly.

**3. Seed the tree.** Dry run first; the script writes nothing without
`--apply`.

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env \
  run --rm motres-seed                                   # prints the plan
docker compose -f deploy/docker-compose.yml --env-file deploy/.env \
  run --rm motres-seed \
    python scripts/migrate_to_workspaces.py --from /seed-src --to /srv/motres \
      --owner vadim@motresres.com --apply \
      --manifest /srv/motres/.seed_manifest.json
```

This is an explicit one-shot on purpose. The old compose seeded `config/` into
the `motor_config` **named volume**, and a named volume is only seeded when it
is *empty* — so the second deploy silently produced a server with no catalog and
no error anywhere.

After the first seed, **new power-device cards** that a later release adds to the image
(`/app/config-seed/devices/*.yaml`) are copied into `/srv/motres/shared/devices/` by the
API/worker at boot (`src/motor_ai_sim/seed_devices.py`): only file names that do not exist
there yet, one `seeded device card X` log line each. An existing shared card is never
overwritten or deleted; if it differs from the image's copy a warning is logged for review.

**4. Verify the migration answers the Stage 0 questions.**

```bash
docker compose ... run --rm motres-seed \
  python scripts/migrate_to_workspaces.py --to /srv/motres \
    --verify /seed-src/reference_answers.json
python scripts/check_case_collisions.py --tree /srv/motres      # must exit 0
```

13 dies visible, the owner's `num_poles`/`num_slots` unchanged, one duty's
`.npz` loading with the torque the reference recorded.

**5. Build and start.**

```bash
# stage 2: build the one image, then start the stack through the state script (never a bare `up -d`)
BUILD_SHA=$(git rev-parse --short HEAD) docker compose -f deploy/docker-compose.yml --env-file deploy/.env build api-image web
bash deploy/bluegreen.sh init "$(git rev-parse --short HEAD)"      # state.env + the upstream file (api-blue)
bash deploy/bluegreen.sh first-start                                # worker, api-blue, then web
docker logs -f deploy-api-blue-1
curl -s localhost:8080/api/health          # {"status":"healthy","role":"api","instance":"blue",...}
curl -s localhost:8080/api/me              # the real readiness probe
```

The compose file builds the API with `WITH_PARDISO=1` (the optional MKL
PARDISO sparse solver, see `THIRD_PARTY_NOTICES`). Triangle was removed on
2026-10-03; gmsh is installed but runs only in its own worker process. The default mesher is Netgen (`netgen-mesher==6.2.2607` in
`requirements.txt`, LGPL, no fallback to gmsh). Check after a build:
`bash deploy/bluegreen.sh exec worker python -c "import netgen.occ, pypardiso"`.

`WITH_PARDISO=1` never installs `intel-openmp` / `intel-cmplr-lib-ur` (2026-09-30
— see `THIRD_PARTY_NOTICES.md` note 2): the image pins `mkl`/`onemkl-license`/
`tbb`/`tcmlib`/`pypardiso` with `--no-deps` and bakes in
`ENV MKL_THREADING_LAYER=SEQUENTIAL`, which is the only layer that never
dlopen()s the now-absent `libiomp5.so`. `/etc/motres/api.env`'s own
`MKL_THREADING_LAYER=SEQUENTIAL` is redundant with the image default but keep
it explicit — it is what an operator would change first, and
`src/motor_ai_sim/simulation/pardiso_threading_guard.py` logs a CRITICAL line
and disables PARDISO (SciPy SuperLU fallback) at boot if it is ever unset or
reset to `INTEL`. Check after a build: `curl -s localhost:8080/api/health`
should show `"mkl": {"threading_layer": "SEQUENTIAL", "pardiso_safe": true,
"libiomp5_mapped": false}`.

**6. TLS.** `certbot` + host nginx in front, proxying to `127.0.0.1:8080`, HSTS,
auto-renew timer. **Not** Cloudflare's orange cloud: the free tier cuts a
proxied request at 100 s and a Ø200 PWM transient runs 93 minutes. Cloudflare is
fine for DNS (grey cloud).

**7. Backups, before the first invite.** See below — and rehearse a restore.

---

## Update procedure

```bash
cd /opt/motres/app
git pull
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

State lives in host bind mounts under `/srv/motres`, so an image rebuild cannot
touch it — that is the whole reason the named volume went away. The seed
one-shot is **not** re-run on an update; it is only for a fresh tree or a
deliberate re-import.

If `requirements.txt` or `constraints.txt` changed, or the Python base image is
a newer one, the build reinstalls the whole native stack (gmsh + OCP + MKL,
~5 min and ~1.5 GB) in exactly the versions of `constraints.txt`. Nothing else
about an update is slow.

## Rollback

1. **The image.** `git checkout <previous tag> && docker compose … up -d --build`.
   The state tree is untouched by a rollback, so this is safe in both directions
   as long as no migration stage changed the on-disk layout between the two.
2. **The state.** `restic restore latest --target /srv/motres.restored`, then
   swap the directories. Hourly snapshots mean at most an hour of a user's work.
   Before the swap, copy the live `/srv/motres/identity/deleted_subjects.jsonl`
   aside. After **any** restore, re-apply account deletions, because a
   snapshot can bring back accounts deleted after it was taken
   (docs/DATA_PROTECTION_2026-09-29.md §2):
   ```bash
   cd /opt/motres/app/deploy
   bash bluegreen.sh exec api python -m motor_ai_sim.account_lifecycle reapply
   # restored register older than the copy you kept aside:
   #   ... account_lifecycle reapply --register <path of the newest copy, inside the container>
   ```
   The server keeps a step-by-step copy of this procedure in
   `/opt/motres/RESTORE.md` (outside the app tree, which a deploy overwrites).
3. **The whole server.** The Windows workstation stays running read-only for two
   weeks after cutover (§ Stage 11). Point DNS back; it is still the same
   `.auth_secret`, so sessions survive.

Rolling back **across** a layout change (single `config/` ⇄ three layers) is not
a rollback, it is a re-migration: run `migrate_to_workspaces.py` again against a
copy, and verify before pointing DNS.

---

## Backups

`systemd/motres-backup.{service,timer}` — restic to a Hetzner Storage Box over
SFTP, hourly, retention 24 hourly / 30 daily / 12 monthly, plus
`restic check --read-data-subset=5%` weekly
(`motres-backup-check.{service,timer}`).

Every store in this codebase is written atomically (tmp + `os.replace`), so a
copy taken mid-solve is at worst one write behind, never half a file. That is
what makes an hourly hot backup legal here.

* config: [`backup/restic.env.example`](backup/restic.env.example)
* what is saved: [`backup/restic-include.txt`](backup/restic-include.txt)
* what is skipped (reproducible caches): [`backup/restic-exclude.txt`](backup/restic-exclude.txt)

```bash
sudo apt install restic
sudo install -m 600 deploy/backup/restic.env.example /etc/motres/restic.env
sudo install -m 644 deploy/backup/restic-{include,exclude}.txt /etc/motres/
sudo -E restic init
sudo systemctl enable --now motres-backup.timer motres-backup-check.timer
```

**Where the secret lives.** Two of them, and both are outside the backup they
protect:

* `AUTH_SECRET` — in `/etc/motres/api.env` (`root:root 0600`), which *is* in the
  backup set, and in a password manager, which is the copy that survives losing
  the server.
* `RESTIC_PASSWORD` — in `/etc/motres/restic.env`, and in the password manager.
  A repository key stored only on the machine it protects protects nothing.

Neither is ever in git, in an image layer, or in a compose file.

## Monitoring

* `systemd/motres-health.{service,timer}` — a minute-by-minute probe of
  `/api/me` **through the public edge**. `/api/health` is liveness only: it is
  an `async def` that answers unconditionally, so it stays green while a wedged
  worker serves nothing. `/api/me` is a sync handler that reads `users.json` —
  a 200 means the loop dispatched, a pool thread was free and the identity store
  parses.
* Alert on: health failing > 300 s (five consecutive runs), queue depth > 2N for
  10 min, disk > 80 %, a backup timer failure.
* `systemd/motres-library-notes.{service,timer}` — once a night: are there new
  notices about the software that runs here (`library_notes.sh`)? One mail to the
  owner when something new and serious is there, none otherwise.

---

## Bare metal (systemd, no Docker)

Containers are the recommendation — the native dependency set is exactly what
you do not want to reproduce by hand on a rebuild, and the image pins it. Use
[`systemd/motres-api.service`](systemd/motres-api.service) when you need
pinning finer than compose's `cpuset`, or on a host where Docker is unwanted.
It expects a venv at `/opt/motres/venv` built the same way:
`pip install -r requirements.txt -c constraints.txt`.

`Restart=always` covers a crash. `WatchdogSec=300` covers the **hang** — process
alive, port open, nothing ever answering — which is the case
`scripts/backend_watchdog.ps1` was written for and which would otherwise be lost
in the port. `src/motor_ai_sim/watchdog_notify.py` is the heartbeat half: it
probes the **event loop** and never the threadpool, because a threadpool
saturated with 90-minute solves is a healthy busy server and killing it would
turn a liveness probe into an outage. It does nothing at all unless systemd sets
`NOTIFY_SOCKET`.

```bash
sudo cp deploy/systemd/motres-*.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now motres-api.service
sudo systemctl enable --now motres-health.timer motres-backup.timer \
                            motres-backup-check.timer
```

---

## Sizing

The FEM transient is CPU-bound (MKL PARDISO): real cores matter, 2–4 GB RAM per
concurrent solve at 200 mm / 2 mm mesh. On the AX42 that is `QUEUE_WORKERS=2`
and, for the **worker**, `cpuset: "0-11"`, leaving four threads for nginx, restic, the host and the two light API
colours (cpuset 12-15). On an AX102: `QUEUE_WORKERS=4`, worker `cpuset: "0-27"`. Memory ceilings: worker 36 GB, each API
colour 5 GB (docs/DEPLOY_STAGE2.md has the budget and how to measure it).

## Private assets (3-D models and closed-motor data, 2026-10-19)

The public repository holds no 3-D model and no closed-motor data. The CAD image build needs the files of `cad/reference/` from the
private repository as a second build context:

```bash
# /srv/motres/private_assets = checkout (or plain copy) of eMotres/motor-ai-sim-private
docker build -f deploy/Dockerfile.cad --build-context private=/srv/motres/private_assets \
  --build-arg GIT_SHA=$(git rev-parse HEAD) -t motres-cad:1.1.3-<tag> .
```

* First time, with no access from the server to GitHub: BEFORE the deploy of this change removes `cad/reference/` from `/opt/motres/app`, run
  `mkdir -p /srv/motres/private_assets/cad && cp -a /opt/motres/app/cad/reference /srv/motres/private_assets/cad/ && rm -f /srv/motres/private_assets/cad/reference/*.py`.
  Later: `git clone` the private repository there (read-only deploy key) and `git pull` on every private-data change.
* `docker-compose.yml` mounts `/srv/motres/private_assets` read-only into api-blue / api-green / worker, so the API finds the CAD
  reference profiles (`cad/reference`) for the CAD export and the profile views. Check from inside the API container:
  `python -c "from motor_ai_sim.cad import store; print(store.find_reference_dir())"` must print that folder. k_end does NOT read
  them: the end-winding factor is one coil rule for every machine (`motor_ai_sim/coil_build.py`, owner 2026-10-30).
* The CAD builds themselves run in the CAD image. To read the passports / S1 models of the closed motors from the checkout
  instead of `/srv/motres/shared/{passports,propeller_s1}`, set `MOTOR_AI_SIM_PRIVATE_DATA=/srv/motres/private_assets` in
  `/etc/motres/api.env` (the shared folders win when present, so this is optional).
* Reviewed reference cards read their audited basis from `/srv/motres/shared/references/basis/*.json` (private repo path
  `config/references/basis/`; the shared folder wins, else `$MOTOR_AI_SIM_PRIVATE_DATA/config/references/basis`). Without it the
  pinned cards fail closed in Configure.
  After every copy run the completeness check (empty output list = complete; the required cards are named inside the
  loader by digest, so a missing record shows up here and fails closed in Configure):
  `cd /opt/motres/app && python -c "from motor_ai_sim import reference_basis as r; print(r.store_problems())"`.
* What the two build contexts would carry, without Docker: `python scripts/cad_context_listing.py --private /srv/motres/private_assets`.

## Testing the image

[`CONTAINER_TEST.md`](CONTAINER_TEST.md) — build the `test` target, run the
suite inside it, and render an L155 report through the container's own
reportlab/python-docx. Run it once on the first server before inviting anyone:
it is the check that the three newly-pinned deps actually work on Linux and that
a Cyrillic duty name renders instead of becoming black boxes.

## Job status mount (US server)

`motres-agent-job` writes `jobs_status.json` into `/var/lib/motres-agent-job` every 10 s (queue, running jobs with measured
cpu / memory, the manifest `job.json` of each: die, configuration, kind, session). The admin catalog reads it to show running
work per motor. `docker-compose.yml` mounts the folder **read-only** at the same path in every application container:

- US: `JOBS_STATUS_DIR=/var/lib/motres-agent-job` in `deploy/.env`. The folder also holds `attempts.jsonl` (world-readable job
  history) and the root-only `state.json` (not readable by the container); nothing in it is writable from the container.
- any other server: leave `JOBS_STATUS_DIR` unset and `mkdir -p /srv/motres/run/jobs_status` once; the application finds no
  file and shows "no status" (never a zero load).
- the mount is the DIRECTORY on purpose: the launcher replaces the file by rename, so a single-file bind would go stale.
- rollback: remove the line (or unset the variable); nothing else depends on it.
