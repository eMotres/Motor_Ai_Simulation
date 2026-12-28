"""Static and stdlib-only checks for the CAD editor hosting contract.

These tests deliberately inspect the deploy sources; they never install, write
under /srv, invoke nginx, or import the application.
"""
from pathlib import Path
import gzip
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NGINX = ROOT / "deploy" / "nginx.conf"
INSTALL = ROOT / "deploy" / "install_cad_editor.sh"


def test_nginx_cad_editor_static_contract():
    text = NGINX.read_text(encoding="utf-8")
    block = re.search(r"location \^~ /cad-editor/ \{(?P<body>.*?)(?=\n    \})", text, re.S).group("body")
    assert "root /srv/web;" in block
    assert "gzip_static on;" in block
    assert "X-Frame-Options SAMEORIGIN always;" in block
    assert "X-Content-Type-Options nosniff always;" in block
    assert "try_files $uri =404;" in block
    assert "application/wasm wasm" in block
    assert "max-age=31536000, immutable" in block
    assert 'Cache-Control "public, max-age=31536000, immutable" always' not in block
    assert "location ~* ^/cad-editor/(?:[^/]+/)*index\\.html$" in text
    assert 'Cache-Control "no-cache" always' in block
    directory = re.search(r"location ~\* \^/cad-editor/\[\^/\]\+/\$ \{(?P<body>.*?)\n        \}", block, re.S)
    assert directory is not None
    assert 'Cache-Control "no-cache" always' in directory.group("body")
    assert "try_files $uri $uri/index.html =404;" in directory.group("body")


def test_nginx_does_not_widen_service_worker_scope():
    text = NGINX.read_text(encoding="utf-8")
    assert "service-worker-allowed" not in text.lower()
    assert "location ^~ /cad-editor/" in text


def test_installer_validates_checksum_paths_types_and_atomic_switch():
    text = INSTALL.read_text(encoding="utf-8")
    for needle in ("sha256sum", "checksum mismatch", "unsafe ZIP path", "external_attr",
                   "duplicate ZIP entry", "colliding ZIP path", "index.html",
                   "gzip.GzipFile", "mtime=0", "flock -x 9", "mv -T"):
        assert needle in text, needle
    assert "rm -rf -- \"$stage\"" in text
    assert "[[ ! -e $target && ! -L $target ]]" in text


def test_synthetic_zip_has_wrapper_and_license_without_path_traversal():
    """Run the embedded extractor in isolation, never the installer or /srv."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        archive = Path(td) / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("solidcraft/index.html", "ok")
            z.writestr("solidcraft/LICENSE.txt", "licence")
            z.writestr("solidcraft/editor.wasm", b"wasm")
        source = INSTALL.read_text(encoding="utf-8")
        blocks = re.findall(r"python3 - \"\$zip_file\" \"\$stage\" <<'PY'\n(.*?)\nPY", source, re.S)
        assert len(blocks) == 1
        stage = Path(td) / "stage"
        stage.mkdir()
        run = subprocess.run([sys.executable, "-c", blocks[0], str(archive), str(stage)], capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        assert (stage / "index.html").read_text() == "ok"
        assert (stage / "LICENSE.txt").read_text() == "licence"

        bad = Path(td) / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("../escape", "x")
        rejected = subprocess.run([sys.executable, "-c", blocks[0], str(bad), str(Path(td) / "bad-stage")], capture_output=True)
        assert rejected.returncode != 0


def _scripts():
    source = INSTALL.read_text(encoding="utf-8")
    blocks = re.findall(r"python3 - [^\n]+ <<'PY'\n(.*?)\nPY", source, re.S)
    assert len(blocks) == 2
    return blocks


def _extract(archive, stage):
    stage.mkdir()
    return subprocess.run([sys.executable, "-c", _scripts()[0], str(archive), str(stage)],
                          capture_output=True, text=True)


def test_extractor_accepts_root_and_wrapper_and_preserves_licenses(tmp_path):
    extractor, compressor = _scripts()
    for prefix in ("", "bundle/"):
        archive = tmp_path / ("wrapped.zip" if prefix else "root.zip")
        stage = tmp_path / ("wrapped" if prefix else "root")
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(prefix + "index.html", b"index")
            z.writestr(prefix + "LICENSE.txt", b"licence bytes")
            z.writestr(prefix + "assets/editor.wasm", b"wasm bytes")
            z.writestr(prefix + "assets/standalone.gz", b"existing standalone")
            z.writestr(prefix + "assets/editor.wasm.gz", b"existing pair")
        result = _extract(archive, stage)
        assert result.returncode == 0, result.stderr
        assert (stage / "LICENSE.txt").read_bytes() == b"licence bytes"
        assert (stage / "assets/standalone.gz").read_bytes() == b"existing standalone"
        compressed = subprocess.run([sys.executable, "-c", compressor, str(stage)],
                                    capture_output=True, text=True)
        assert compressed.returncode == 0, compressed.stderr
        assert gzip.decompress((stage / "index.html.gz").read_bytes()) == b"index"
        assert gzip.decompress((stage / "assets/editor.wasm.gz").read_bytes()) == b"wasm bytes"
        assert (stage / "assets/standalone.gz").read_bytes() == b"existing standalone"


def test_extractor_rejects_unsafe_paths_types_collisions_and_missing_index(tmp_path):
    cases = [([("../escape", b"x")], "unsafe ZIP path"),
             ([("/absolute", b"x")], "unsafe ZIP path"),
             ([("folder\\escape", b"x")], "unsafe ZIP path"),
             ([("index.html", b"ok"), ("file", b"x"), ("file/child", b"y")], "colliding ZIP path"),
             ([("LICENSE.txt", b"x")], "index.html")]
    for n, (entries, reason) in enumerate(cases):
        archive = tmp_path / f"bad-{n}.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for name, data in entries:
                z.writestr(name, data)
        result = _extract(archive, tmp_path / f"bad-{n}")
        assert result.returncode != 0 and reason in result.stderr
    archive = tmp_path / "symlink.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("index.html", b"ok")
        link = zipfile.ZipInfo("outside")
        link.create_system = 3
        link.external_attr = (0o120777 << 16)
        z.writestr(link, b"target")
    result = _extract(archive, tmp_path / "symlink")
    assert result.returncode != 0 and "unsafe ZIP entry type" in result.stderr
