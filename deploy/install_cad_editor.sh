#!/usr/bin/env bash
set -euo pipefail

# Install one immutable release outside the switched web builds.
if [[ $# -ne 2 || ! -f $1 || ! $2 =~ ^[[:xdigit:]]{64}$ ]]; then
  echo "usage: $0 <zip> <sha256>" >&2
  exit 2
fi
zip_file=$1
expected=${2,,}
version=0.75.0
root=/srv/motres/web/cad-editor
target="$root/$version"
actual=$(sha256sum -- "$zip_file" | awk '{print tolower($1)}')
[[ $actual == "$expected" ]] || { echo 'checksum mismatch' >&2; exit 1; }
mkdir -p -- "$root"
chmod 755 -- "$root"
exec 9>"$root/.install.lock"
flock -x 9
[[ ! -e $target && ! -L $target ]] || { echo "version already exists: $target" >&2; exit 1; }
stage=$(mktemp -d "$root/.cad-editor-$version.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
chmod 755 -- "$stage"

python3 - "$zip_file" "$stage" <<'PY'
import os, stat, sys, zipfile

archive, stage = sys.argv[1:]
with zipfile.ZipFile(archive) as z:
    entries = []
    seen = set()
    for info in z.infolist():
        name = info.filename
        raw = name[:-1] if info.is_dir() else name
        parts = raw.split('/')
        if (not raw or name.startswith('/') or '\\' in name or ':' in parts[0]
                or any(part in ('', '.', '..') for part in parts)):
            raise SystemExit(f'unsafe ZIP path: {name!r}')
        mode = (info.external_attr >> 16) & 0xffff
        kind = stat.S_IFMT(mode)
        if kind not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG):
            raise SystemExit(f'unsafe ZIP entry type: {name!r}')
        if name in seen:
            raise SystemExit(f'duplicate ZIP entry: {name!r}')
        seen.add(name)
        entries.append((info, parts))
    files = [(info, parts) for info, parts in entries if not info.is_dir()]
    if not files:
        raise SystemExit('ZIP has no files')
    top = {parts[0] for _, parts in entries}
    wrapper = next(iter(top)) if len(top) == 1 and all(len(parts) > 1 for _, parts in files) else None
    installed = set()
    for info, parts in files:
        rel = parts[1:] if wrapper else parts
        name = '/'.join(rel)
        if name in installed or any('/'.join(rel[:i]) in installed for i in range(1, len(rel))):
            raise SystemExit(f'colliding ZIP path: {name!r}')
        installed.add(name)
    for name in installed:
        if any(other.startswith(name + '/') for other in installed):
            raise SystemExit(f'colliding ZIP path: {name!r}')
    for info, parts in files:
        rel = parts[1:] if wrapper else parts
        out = os.path.join(stage, *rel)
        os.makedirs(os.path.dirname(out), mode=0o755, exist_ok=True)
        with z.open(info) as src, open(out, 'xb') as dst:
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)
        os.chmod(out, 0o644)
    if 'index.html' not in installed:
        raise SystemExit('ZIP must contain index.html at its root or in one wrapper directory')
    for base, dirs, _ in os.walk(stage):
        os.chmod(base, 0o755)
        for dirname in dirs:
            os.chmod(os.path.join(base, dirname), 0o755)
PY

# Generate deterministic gzip sidecars without holding an asset in memory.
python3 - "$stage" <<'PY'
import gzip, os, sys

for base, _, names in os.walk(sys.argv[1]):
    for name in sorted(names):
        if name.endswith('.gz'):
            continue
        path = os.path.join(base, name)
        with open(path, 'rb') as src, open(path + '.gz', 'wb') as raw:
            with gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0) as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
        os.chmod(path + '.gz', 0o644)
PY

[[ ! -e $target && ! -L $target ]] || { echo "version already exists: $target" >&2; exit 1; }
mv -T -- "$stage" "$target"
trap - EXIT
echo "installed cad editor $version"
