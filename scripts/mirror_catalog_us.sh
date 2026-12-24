#!/usr/bin/env bash
# US catalog mirror job (docs/regions/DESIGN.md sections 7 and 12).  Host side, run as root by motres-catalog-mirror.timer on
# the US server every 15 minutes.  EU authors the OPEN library; US mirrors it read-only.
#
#   1. plan   pull the manifest and the per-die extracts from EU over the signed peer channel (WireGuard), compare them with
#             what this job installed last time, REFUSE if the US copy has local edits, write plan.json + fetch.txt
#   2. rsync  fetch exactly the files of fetch.txt from EU's READ-ONLY rsync module over WireGuard
#   3. apply  delete the delete list, re-hash what was fetched against the manifest, merge the per-die extracts into the US
#             stores (.duty_results.json, end_effect_passports.json, die_access.json), record the state
#
# Usage:   bash mirror_catalog_us.sh [--init] [--prune-leftovers]
#   --init              first run only: adopt the library copy that is already on US (without it a first run refuses)
#   --prune-leftovers   also delete files of dies EU does not mirror that an earlier hand copy left on US
#
# Exit codes: 0 ok / in sync | 2 local edits or a colliding file (nothing touched) | 3 first run without --init |
#             5 a fetched file did not match the manifest (state is consistent, the next run refetches) |
#             6 not a US server in multi-region mode | 7 a file or row that must go could not be removed, or a store is corrupt
#             (the unit shows "failed": a de-published die must not linger on US) |
#             75 EU or rsync did not answer (temporary; the unit treats it as success) |
#             8 the same, but the last complete run is more than 6 hours old: the mirror stands still (the unit shows "failed")
# How old the copy is, everybody on the server can see: the time of /var/lib/motres-catalog-mirror/last_ok = the last complete run.
# Files fetched by rsync are owned by the application user (10001:10001, D755/F644) so the worker can delete them later; the
# work directory is created for that user too.
# Overridable for a rehearsal: MOTRES_APP MOTRES_MIRROR_DIR MOTRES_SHARED MOTRES_MIRROR_RSYNC MOTRES_BLUEGREEN RSYNC
#                              MOTRES_APP_UID (default 10001) MOTRES_MIRROR_HOST_DIR MOTRES_MIRROR_STALE_H.
set -uo pipefail

APP=${MOTRES_APP:-/opt/motres/app}
WORK=${MOTRES_MIRROR_DIR:-/srv/motres/identity/mirror}          # the same path inside the worker container
SHARED=${MOTRES_SHARED:-/srv/motres/shared}
SRC=${MOTRES_MIRROR_RSYNC:-rsync://10.77.0.1/motres-library/}   # EU's WireGuard address, read-only module
BG=${MOTRES_BLUEGREEN:-$APP/deploy/bluegreen.sh}
RSYNC=${RSYNC:-rsync}
APP_UID=${MOTRES_APP_UID:-10001}                                # the image's `motres` user
HOST=${MOTRES_MIRROR_HOST_DIR:-/var/lib/motres-catalog-mirror}  # root's own: lock, "unfinished", "last_ok"
STALE_H=${MOTRES_MIRROR_STALE_H:-6}
MIRROR=(bash "$BG" exec worker python -m motor_ai_sim.regions.catalog_mirror)

note() { echo "$(date -u +%T) mirror: $*"; }

INIT=() PRUNE=()
for a in "$@"; do
  case "$a" in
    --init) INIT=(--init);;
    --prune-leftovers) PRUNE=(--prune-leftovers);;
    *) echo "usage: $0 [--init] [--prune-leftovers]" >&2; exit 64;;
  esac
done

# The work directory belongs to the application user: the worker container writes plan.json, the state file and the exclude
# list there.  (This script runs as root; never leave root-owned files in it.  Its own marks are in $HOST, not there.)
[ ! -L "$WORK" ] || { note "$WORK is a link"; exit 1; }
install -d -o "$APP_UID" -g "$APP_UID" -m 0750 "$WORK" || { note "cannot create $WORK"; exit 1; }
mkdir -p "$HOST" || { note "cannot create $HOST"; exit 1; }
[ -e "$HOST/last_ok" ] || touch -r "$WORK/catalog_mirror_state.json" "$HOST/last_ok" 2>/dev/null || touch "$HOST/last_ok"

stands_still() { [ -z "$(find "$HOST/last_ok" -maxdepth 0 -mmin "-$((STALE_H * 60))" 2>/dev/null)" ]; }
later() {   # a passing failure.  75 is "success" for the unit, so it may not go on for ever: in December 2026 the copy stood still for 19 days
  note "$*"
  stands_still || exit 75
  note "STANDS STILL: the last complete run is more than $STALE_H hours old ($(date -u -r "$HOST/last_ok" +%FT%TZ))"
  exit 8
}

exec 9>>"$HOST/lock"
if ! flock -n 9; then
  stands_still && later "another run has been in progress for hours"
  note "another run is in progress"; exit 0
fi

# "unfinished" = files were being fetched and are not in the state file yet (a reboot or the unit's time limit cut the run off).  They
# must be recorded first: the plan would take them for local edits and refuse, this time and every time after.
if [ -e "$HOST/unfinished" ]; then
  note "the run before was cut off: recording what it fetched"
  "${MIRROR[@]}" apply
  rc=$?
  case $rc in   # 2, 3, 4: there is no such plan any more (somebody ran `plan` by hand); the plan below then says what it sees
    0|[2-7]) rm -f "$HOST/unfinished";;
    *) later "the worker did not take it ($rc)";;
  esac
fi

"${MIRROR[@]}" plan "${INIT[@]}" "${PRUNE[@]}"
rc=$?
case $rc in
  0) ;;
  2) note "REFUSED: the US copy has local edits or a colliding file; nothing was changed (US never authors the library)"; exit 2;;
  3) note "REFUSED: first run; check the copy on US, then run once with --init"; exit 3;;
  4) later "EU did not answer; will retry";;
  6) note "this is not a US server in multi-region mode"; exit 6;;
  *) note "plan failed ($rc)"; exit "$rc";;
esac

fetch_rc=0
if [ -s "$WORK/fetch.txt" ]; then
  touch "$HOST/unfinished"
  note "fetching $(wc -l < "$WORK/fetch.txt") file(s)"
  # --files-from: exactly the listed paths, nothing else; the module is read-only on EU.  No --delete here: deletions are
  # decided by the plan and only for files this job installed.
  # -lpt without -r: only the listed files, never a directory tree.  --chown/--chmod: the files must be the application
  # user's, not root's (rsync runs as root here), or the worker could never delete a de-published die.
  "$RSYNC" -lpt --chown="$APP_UID:$APP_UID" --chmod=D755,F644 --omit-dir-times --timeout=120 \
    --files-from="$WORK/fetch.txt" "$SRC" "$SHARED/"
  fetch_rc=$?
fi

# Also after a failed rsync: it may have replaced some files already, and only `apply` records them (what is missing is reported as "bad"
# and fetched by the next run).  Without this the next plan would take them for local edits.
"${MIRROR[@]}" apply
rc=$?
case $rc in 0|5|7) rm -f "$HOST/unfinished";; esac
[ "$fetch_rc" = 0 ] || [ "$rc" != 5 ] || later "rsync failed ($fetch_rc); what arrived is recorded, the next run fetches the rest"
case $rc in
  0) touch "$HOST/last_ok"; note "done";;
  5) note "a fetched file did not match the manifest (EU changed it mid-run?); the next run refetches";;
  7) note "FAILED: something that must be removed could not be (or a store is corrupt); nothing was lost, the next run retries";;
  *) note "apply failed ($rc)";;
esac
exit $rc
