#!/usr/bin/env python3
"""cad-model: the stored 3-D model of a motor, the same one the page "Model editor" opens (owner 2026-12-28: one file, every change kept, a way back).

  cad-model list
  cad-model history ID                                      versions, the newest first: number, time, author, note
  cad-model get ID [--version vNNNN.sc] --out FILE          the newest version, or an older one; prints which version it is
  cad-model put ID FILE --based-on vNNNN.sc --note TEXT     store FILE (a design saved as .json) as the next version
  cad-model put ID FILE --based-on vNNNN.sc --note TEXT --title TITLE  store a version, then rename the model
  cad-model rename ID --title TITLE                         rename the stored model
  cad-model return ID vNNNN.sc --based-on vNNNN.sc          the content of an older version becomes the newest one; nothing is deleted
  cad-model new PROJECT FILE --title TITLE --note NOTE      create a model in the project

Run it inside a lease:  agent-account run --read-only -- cad-model get ID --out m.sc     (new, put, rename and return need an ordinary writing lease)
``--based-on`` is the version the work started from (what ``get`` printed).  When somebody stored a newer one meanwhile, the site refuses: get
it, make the change again on it.  An edit is made on the same model with its history (``solidcraft-cli run edit.json --in m.sc --save m.json``),
never on a rebuilt or imported copy, so the single steps can still be undone.  Exit 0 done, 1 refused, 2 wrong use."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_account  # noqa: E402

BASE = "api/cad-editor/models"
MAX_DESIGN = 16 * 1024 * 1024


def _project_names(model):
    """Return the projects attached to a model, preferring optional titles."""
    projects = model.get("projects") or []
    titles = model.get("project_titles")
    if isinstance(titles, dict):
        return [str(titles.get(project, project)) for project in projects]
    if isinstance(titles, list) and len(titles) == len(projects):
        return [str(title or project) for project, title in zip(projects, titles)]
    return [str(project) for project in projects]


def _single_line(value):
    """Make a server refusal safe for a one-line terminal diagnostic."""
    return " ".join(str(value).split())


def _http_reason(error):
    raw = error.read().decode("utf-8", "replace")
    try:
        detail = json.loads(raw).get("detail", "")
    except (ValueError, AttributeError):
        detail = raw
    if isinstance(detail, dict):
        detail = detail.get("message", detail.get("error", ""))
    elif isinstance(detail, list):
        detail = "; ".join(str(item) for item in detail)
    return _single_line(detail) or _single_line(error.reason)


def _rename(call, model_id, title):
    answer = json.loads(call(BASE)[1])
    models = answer.get("models", []) if isinstance(answer, dict) else []
    if not isinstance(models, list):
        raise ValueError("the site did not return a model list")
    model = next((row for row in models if isinstance(row, dict) and row.get("id") == model_id), None)
    if model is None:
        raise ValueError("model %s was not found in the accessible model list" % model_id)
    projects = model.get("projects")
    if not isinstance(projects, list) or not projects or not isinstance(projects[0], str) or not projects[0]:
        raise ValueError("the model is not attached to an accessible project")
    path = "api/projects/%s/cad/models/%s" % (urllib.parse.quote(projects[0], safe=""),
                                              urllib.parse.quote(model_id, safe=""))
    call(path, "PATCH", body=json.dumps({"title": title}))


def design_text(path):
    """The design as text; a packed .sc or a STEP is refused here, before anything is sent."""
    data = Path(path).read_bytes()
    if len(data) > MAX_DESIGN:
        raise ValueError("%s is larger than 16 MiB" % path)
    try:
        text = data.decode("utf-8")
        ok = isinstance(json.loads(text), dict)
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("%s is not a design saved as JSON (solidcraft-cli run --in m.sc --save m.json)" % path)
    return text


def main(argv=None, call=agent_account.api_bytes):
    ap = argparse.ArgumentParser(prog="cad-model", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    sub.add_parser("list")
    new = sub.add_parser("new")
    new.add_argument("project")
    new.add_argument("file")
    new.add_argument("--title", required=True)
    new.add_argument("--note", required=True)
    new.add_argument("--session", default=os.environ.get("AGENT_SESSION", ""))
    rename = sub.add_parser("rename")
    rename.add_argument("id")
    rename.add_argument("--title", required=True)
    for name in ("history", "get", "put", "return"):
        p = sub.add_parser(name)
        p.add_argument("id")
        if name == "get":
            p.add_argument("--version")
            p.add_argument("--out", required=True)
        if name == "put":
            p.add_argument("file")
            p.add_argument("--note", required=True)
            p.add_argument("--title")
        if name == "return":
            p.add_argument("version")
        if name in ("put", "return"):
            p.add_argument("--based-on", required=True)
            p.add_argument("--session", default=os.environ.get("AGENT_SESSION", ""))
    a = ap.parse_args(argv)
    url = "%s/%s" % (BASE, urllib.parse.quote(getattr(a, "id", ""), safe=""))
    try:
        if a.do == "list":
            for m in json.loads(call(BASE)[1])["models"]:
                line = "%s\t%s\t%s" % (m["id"], m["version"], m["title"])
                projects = _project_names(m)
                if projects:
                    line += "\t%s" % ",".join(projects)
                print(line)
        elif a.do in ("history", "get"):
            rows = json.loads(call(url + "/history")[1])["versions"]
            if a.do == "history":
                for r in rows:
                    print("\t".join((r["version"], r["at"], r["author"] or "-", r["note"] or "-")))
            else:
                row = next((r for r in rows if r["version"] == (a.version or rows[0]["version"])), None)
                if row is None:
                    raise ValueError("the model has no version %s" % a.version)
                data = call("%s/versions/%s/file" % (url, row["version"]))[1]
                Path(a.out).write_bytes(data)
                print("%s\t%s\t%d bytes\t%s" % (row["version"], row["format"], len(data), a.out))
        elif a.do == "new":
            text = design_text(a.file)
            body = {"title": a.title, "text": text, "note": a.note, "session": a.session}
            answer = json.loads(call("api/cad-editor/projects/%s/models" % urllib.parse.quote(a.project, safe=""),
                                     "POST", body=json.dumps(body))[1])
            if not isinstance(answer, dict):
                raise ValueError("the site did not return a model id and version number; the model may have been created, check cad-model list before retrying")
            model_id, version = answer.get("id"), answer.get("version")
            if not isinstance(model_id, str) or not model_id or isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 9999:
                raise ValueError("the site did not return a model id and version number; the model may have been created, check cad-model list before retrying")
            print("created model %s version v%04d.sc" % (model_id, version))
        elif a.do == "rename":
            _rename(call, a.id, a.title)
            print("renamed %s" % a.id)
        else:
            body = {"based_on": a.based_on, "session": a.session}
            body.update({"text": design_text(a.file), "note": a.note} if a.do == "put" else {"version": a.version})
            answer = json.loads(call(url + ("" if a.do == "put" else "/return"), "PUT" if a.do == "put" else "POST", body=json.dumps(body))[1])
            print("stored as %s (based on %s)" % (answer["version"], answer["based_on"]))
            if a.do == "put" and a.title is not None:
                try:
                    _rename(call, a.id, a.title)
                    print("renamed %s" % a.id)
                except urllib.error.HTTPError as exc:
                    print("version IS saved, but the title is not: refused (%s): %s" % (exc.code, _http_reason(exc)), file=sys.stderr)
                    return 1
                except Exception as exc:
                    print("version IS saved, but the title is not: %s" % _single_line(exc), file=sys.stderr)
                    return 1
        return 0
    except urllib.error.HTTPError as e:
        why = _http_reason(e)
        print("cad-model: refused (%s): %s" % (e.code, why or e.reason), file=sys.stderr)
        return 1
    except (OSError, ValueError, PermissionError) as e:
        cut = isinstance(getattr(e, "reason", e), (BrokenPipeError, ConnectionResetError))
        print("cad-model: %s%s" % (e, "; the site refused the upload before it was sent: use an ordinary lease, without --production" if cut else ""), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
