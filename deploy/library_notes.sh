#!/bin/bash
# What runs on this server, for motor_ai_sim.library_notes: one line per package, place <TAB> ecosystem <TAB> name <TAB> version [<TAB> build].
#   bash library_notes.sh                                                                          print the list
#   bash library_notes.sh | bash bluegreen.sh exec api python -m motor_ai_sim.library_notes        what is new (nothing sent or remembered)
# Reads names and versions only, changes nothing.  Every running container: its Python packages (not those installed from a folder: our own),
# the Python itself, nginx, node, postgres.  And the lock file of the deployed pages.
set -uo pipefail
APP=${MOTRES_APP:-/opt/motres/app}; DOCKER=${DOCKER:-docker}; PYTHON=${PYTHON:-python3}
packages='import importlib.metadata as m, platform
print("Bitnami\tpython\t" + platform.python_version())
for d in m.distributions():
    if not d.read_text("direct_url.json"): print("PyPI\t%s\t%s" % (d.metadata["Name"], d.version))'
lock='import json, sys
for k, p in json.load(open(sys.argv[1], encoding="utf-8"))["packages"].items():
    if "node_modules/" in k and p.get("version") and not p.get("link"):
        print("\t".join(["pages", "npm", p.get("name") or k.split("node_modules/")[-1], p["version"]] + (["build"] if p.get("dev") else [])))'
program() {   # container, name on the list, what stands before the version, command
  timeout 20 "$DOCKER" exec "$1" "${@:4}" 2>&1 </dev/null | tr -d '\r' | sed -nE "s#^$3([0-9]+(\.[0-9]+)+).*#$1\tBitnami\t$2\t\1#p"
}
for c in $("$DOCKER" ps --format '{{.Names}}' | tr -d '\r' | grep -v '^agentjob-'); do
  timeout 60 "$DOCKER" exec "$c" python3 -c "$packages" 2>/dev/null </dev/null | tr -d '\r' | sed -nE "s/^(PyPI|Bitnami)\t/$c\t\1\t/p"
  program "$c" nginx 'nginx version: nginx/' nginx -v
  program "$c" node v node -v
  program "$c" postgresql 'postgres \(PostgreSQL\) ' postgres -V
done
[ ! -f "$APP/web/package-lock.json" ] || "$PYTHON" -c "$lock" "$APP/web/package-lock.json"
exit 0
