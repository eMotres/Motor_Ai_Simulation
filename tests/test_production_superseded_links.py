"""A file a published revision superseded leaves the part's links (owner 2026-12-04): the publish drops it in the same write that archives the document, the guard
lets a leftover link go while a file of the current revision stays protected, and the one-off repair finds what older publishes left.  Generic fixtures only."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import models, store, superseded_links
from tests.test_production_released_files import F1, F2, err_of, put_bytes
from tests.test_production_revision_alert import CFG, DIE, doc, production, publish

S1, S2 = "file_id_000000a1", "file_id_000000a2"


def _setup():
    """Revision 1.0 released drawing F1 and STEP S1 (documents doc_1 / doc_3); F2 and S2 are uploaded afterwards and the part links the old AND the new drawing."""
    docs = [dict(doc(1, "holder_v1.2.pdf"), file_id=F1), dict(doc(3, "holder_v1.2.step"), file_id=S1)]
    store.save_file(DIE, CFG, "documents.json", {"documents": docs})
    store.save_file(DIE, CFG, "parts.json", {"parts": [{"id": "p1", "name": {"en": "Holder", "zh": "支架"}, "optional_step": {"file_id": S1, "name": "holder_v1.2.step"},
                                                        "drawing_files": [{"file_id": F1, "name": "holder_v1.2.pdf", "kind": "pdf"}]}]})
    for f in (F1, S1):
        put_bytes(f)
    publish(notify=False)
    for f in (F2, S2):
        put_bytes(f, b"new")
    new = [dict(doc(2, "holder_v1.3.pdf", uploaded="2999-01-01T00:00:00"), file_id=F2), dict(doc(4, "holder_v1.3.step", uploaded="2999-01-01T00:00:00"), file_id=S2)]
    store.mutate_file(DIE, CFG, "documents.json", lambda d: d["documents"].extend(new))


def _pair():
    return [{"old_doc_id": "doc_1", "new_doc_id": "doc_2"}, {"old_doc_id": "doc_3", "new_doc_id": "doc_4"}]


def _part():
    return store.load_file(DIE, CFG, "parts.json")["parts"][0]


def _stale_state():
    """What older publishes left: the part still links the superseded drawing next to the new one, and the superseded STEP."""
    def m(d):
        p = d["parts"][0]
        p["drawing_files"] = [{"file_id": F1, "name": "holder_v1.2.pdf", "kind": "pdf"}, {"file_id": F2, "name": "holder_v1.3.pdf", "kind": "pdf"}]
        p["optional_step"] = {"file_id": S1, "name": "holder_v1.2.step"}
    with store.relink_scope(DIE, CFG):
        store.mutate_file(DIE, CFG, "parts.json", m)


def test_publishing_a_supersedes_pair_drops_the_old_link_and_keeps_the_old_file_and_record():
    with production():
        _setup()
        def both(d):
            d["parts"][0]["drawing_files"].append({"file_id": F2, "name": "holder_v1.3.pdf", "kind": "pdf"})
        store.mutate_file(DIE, CFG, "parts.json", both)
        rev = publish(supersedes=_pair())
        p = _part()
        assert [f["file_id"] for f in p["drawing_files"]] == [F2]                       # the new one was linked: the old link just goes
        assert p["optional_step"]["file_id"] == S2                                      # the model link follows the replacement
        docs = {d["id"]: d for d in store.load_file(DIE, CFG, "documents.json")["documents"]}
        assert docs["doc_1"]["status"] == "superseded" and store.read_uploaded_file(DIE, CFG, F1).read_bytes()          # kept, archived
        assert [r["file_id"] for r in rev["files"]["superseded"]] == [F1, S1]           # history stays on the revision record


def test_a_replacement_that_is_not_linked_takes_the_place_of_the_old_link():
    with production():
        _setup()
        publish(supersedes=_pair())
        assert [(f["file_id"], f["name"]) for f in _part()["drawing_files"]] == [(F2, "holder_v1.3.pdf")]


def test_a_leftover_link_to_a_superseded_file_can_be_removed_but_a_current_released_file_cannot():
    with production():
        _setup()
        publish(supersedes=_pair())
        _stale_state()
        store.mutate_file(DIE, CFG, "parts.json", lambda d: d["parts"][0].update({"drawing_files": [f for f in d["parts"][0]["drawing_files"] if f["file_id"] != F1]}))
        assert [f["file_id"] for f in _part()["drawing_files"]] == [F2]                 # the superseded link left
        e = err_of(lambda: store.mutate_file(DIE, CFG, "parts.json", lambda d: d["parts"][0].update({"drawing_files": []})))
        assert e.status_code == 409 and e.code == "production.released_file"            # F2 belongs to the published revision 1.1


def test_the_repair_lists_in_a_dry_run_changes_on_apply_audits_once_and_is_idempotent():
    with production():
        _setup()
        publish(supersedes=_pair())
        _stale_state()
        before = _part()
        dry = superseded_links.repair_all(apply=False)
        assert len(dry) == 1 and dry[0]["die"] == DIE and dry[0]["config"] == CFG
        assert {(c["what"], c["action"]) for c in dry[0]["changes"] if c["action"] not in superseded_links.INFO} == {("drawing", "dropped"), ("model", "replaced")}
        assert _part() == before                                                         # a dry run writes nothing
        done = superseded_links.repair_all(apply=True)
        assert done == dry or [c["changes"] for c in done] == [c["changes"] for c in dry]
        p = _part()
        assert [f["file_id"] for f in p["drawing_files"]] == [F2] and p["optional_step"]["file_id"] == S2
        import json
        audit = [json.loads(l) for l in store.audit_path(DIE, CFG).read_text(encoding="utf-8").splitlines() if "superseded_links" in l]
        assert len(audit) == 1 and audit[0]["action"] == "update"
        todo = lambda rows: [c for r in rows for c in r["changes"] if c["action"] not in superseded_links.INFO]            # noqa: E731
        assert todo(superseded_links.repair_all(apply=True)) == [] and todo(superseded_links.repair_all(apply=False)) == []


def test_a_chain_of_replacements_ends_at_the_latest_file():
    revs = [{"files": {"superseded": [{"file_id": "a", "replaced_by": {"file_id": "b", "name": "b.pdf"}}]}},
            {"files": {"superseded": [{"file_id": "b", "replaced_by": {"file_id": "c", "name": "c.pdf"}}]}}]
    r = superseded_links.replacements(revs)
    assert r["a"]["file_id"] == "c" and r["b"]["file_id"] == "c"


def test_a_swapped_link_takes_its_kind_from_the_new_file_not_the_old_link():
    """Live case (revision 1.5): the old DXF link was stored as kind png; the link the swap writes must be dxf."""
    doc = {"parts": [{"id": "p1", "drawing_files": [{"file_id": "old", "name": "Board_X_flat_revA.dxf", "kind": "png"}], "optional_step": None}]}
    superseded_links.swap(doc, {"old": {"file_id": "new", "name": "Board_X_flat_revB.dxf"}})
    assert doc["parts"][0]["drawing_files"] == [{"file_id": "new", "name": "Board_X_flat_revB.dxf", "kind": "dxf"}]
    pdf = {"parts": [{"id": "p1", "drawing_files": [{"file_id": "old", "name": "B_drawing_revA.pdf", "kind": "png"}], "optional_step": None}]}
    superseded_links.swap(pdf, {"old": {"file_id": "new", "name": "B_drawing_revB.pdf"}})
    assert pdf["parts"][0]["drawing_files"][0]["kind"] == "pdf"
