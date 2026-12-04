"""A revision publish is all or nothing (owner 2026-12-04, 1.6 of a live production): a document-only supersede pair on a production whose parts hold released files
publishes; a failure after the files were written leaves no revision record and the files as they were; ``finish_publish`` completes what a half-written revision
lacks (dry run by default).  Generic fixtures only."""
from __future__ import annotations

import copy

import pytest

from motor_ai_sim.production import finish_publish, models, store
from tests.test_production_released_files import F1, F2, F3, put_bytes, setup_released
from tests.test_production_revision_alert import CFG, DIE, doc, production, publish


def _two_documents():
    """Release 1.0 (part p1 links F1), then upload F2 and F3 as plain documents that NO part links."""
    setup_released()
    for f in (F2, F3):
        put_bytes(f, b"x")
    new = [dict(doc(2, "Assembly_X_3d_revE.step", part_id=None, uploaded="2999-01-01T00:00:00"), file_id=F2),
           dict(doc(3, "Assembly_X_3d_revF.step", part_id=None, uploaded="2999-01-02T00:00:00"), file_id=F3)]
    store.mutate_file(DIE, CFG, "documents.json", lambda d: d["documents"].extend(new))


def _pair():
    return [{"old_doc_id": "doc_2", "new_doc_id": "doc_3"}]


def test_a_document_only_pair_publishes_and_leaves_the_released_part_files_alone():
    with production():
        _two_documents()
        parts_before = store.load_file(DIE, CFG, "parts.json")
        rev = publish(supersedes=_pair(), notify=False)
        assert rev["number"] == "1.1" and [r["file_id"] for r in rev["files"]["superseded"]] == [F2]
        assert store.load_file(DIE, CFG, "parts.json") == parts_before                 # the part still links its released drawing
        docs = {d["id"]: d for d in store.load_file(DIE, CFG, "documents.json")["documents"]}
        assert docs["doc_2"]["status"] == "superseded" and "status" not in docs["doc_3"]
        assert store.load_file(DIE, CFG, "production.json")["current_revision"] == "1.1"


def test_a_failure_after_the_files_were_written_leaves_no_revision_and_the_files_as_they_were(monkeypatch):
    with production():
        _two_documents()
        before = {n: copy.deepcopy(store.load_file(DIE, CFG, n)) for n in ("documents.json", "parts.json", "production.json", "revisions.json")}
        real = store.mutate_file

        def broken(die, config, name, mutator):
            if name == "production.json" and getattr(mutator, "__name__", "") == "<lambda>":      # the write of the current revision, after the files and the record
                raise RuntimeError("disk full")
            return real(die, config, name, mutator)

        monkeypatch.setattr(store, "mutate_file", broken)
        with pytest.raises(RuntimeError, match="disk full"):
            publish(supersedes=_pair(), notify=False)
        monkeypatch.setattr(store, "mutate_file", real)
        for name, was in before.items():
            assert store.load_file(DIE, CFG, name) == was, name                           # no record, nothing archived, nothing relinked


def test_finish_publish_lists_and_completes_what_a_half_written_revision_lacks_and_is_idempotent():
    with production() as mail:
        _two_documents()
        publish(supersedes=_pair(), notify=False)                                          # the record, the archive and the current revision exist; no alert
        dry = finish_publish.finish_publish(DIE, CFG, "1.1")
        assert [t["step"] for t in dry["todo"]] == ["alert"] and dry["applied"] is False
        assert mail.sent == [] and store.load_file(DIE, CFG, "threads.json")["threads"] == []      # a dry run sends and writes nothing
        # a revision that also lacks the archive and the current revision
        snap = {n: copy.deepcopy(store.load_file(DIE, CFG, n)) for n in ("documents.json", "production.json")}
        def undo(d):
            for x in d["documents"]:
                if x["id"] == "doc_2":
                    for k in ("status", "archived_at", "superseded_by"):
                        x.pop(k, None)
        with store.revision_scope(DIE, CFG):
            store.mutate_file(DIE, CFG, "documents.json", undo)
        store.mutate_file(DIE, CFG, "production.json", lambda d: d.update({"current_revision": "1.0"}))
        dry = finish_publish.finish_publish(DIE, CFG, "1.1")
        assert [t["step"] for t in dry["todo"]] == ["archive", "current", "alert"]
        done = finish_publish.finish_publish(DIE, CFG, "1.1", apply=True)
        assert done["applied"] is True
        docs = {d["id"]: d for d in store.load_file(DIE, CFG, "documents.json")["documents"]}
        assert docs["doc_2"]["status"] == "superseded" and store.load_file(DIE, CFG, "production.json")["current_revision"] == "1.1"
        threads = store.load_file(DIE, CFG, "threads.json")["threads"]
        assert threads and any(m.get("system") for m in threads[0]["messages"])             # the standard "Revision 1.1 was published" line
        assert store.load_file(DIE, CFG, "revisions.json")["revisions"][-1].get("alert")
        assert finish_publish.finish_publish(DIE, CFG, "1.1")["todo"] == []                 # nothing left
        assert finish_publish.finish_publish(DIE, CFG, "1.1", apply=True)["applied"] is False
        with pytest.raises(ValueError):
            finish_publish.finish_publish(DIE, CFG, "9.9")
