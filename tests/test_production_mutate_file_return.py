"""``store.mutate_file`` takes a mutator that edits in place and returns None, or returns the WHOLE document; a stray return value (the list of changes of a swap, a bool
from ``x and None``) would have become the content of the file (the 1.6 incident, owner 2026-12-04) and is refused with a clear error.  Generic fixtures only."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import store
from tests.test_production_revision_alert import CFG, DIE, production


def test_a_stray_return_value_is_refused_and_the_file_is_untouched():
    with production():
        store.save_file(DIE, CFG, "parts.json", {"parts": [{"id": "p1", "name": {"en": "A"}}]})
        before = store.load_file(DIE, CFG, "parts.json")
        for stray in ([], False, True, 0, "x", [{"id": "p1"}], {}, {"other": 1}):
            with pytest.raises(store.MutatorReturnError, match="parts.json"):
                store.mutate_file(DIE, CFG, "parts.json", lambda d, v=stray: v)
        assert store.load_file(DIE, CFG, "parts.json") == before


def test_an_in_place_edit_and_a_whole_document_still_work():
    with production():
        store.save_file(DIE, CFG, "parts.json", {"parts": []})
        store.mutate_file(DIE, CFG, "parts.json", lambda d: d["parts"].append({"id": "p1"}))        # list.append returns None
        assert [p["id"] for p in store.load_file(DIE, CFG, "parts.json")["parts"]] == ["p1"]
        out = store.mutate_file(DIE, CFG, "parts.json", lambda d: {"parts": [{"id": "p2"}]})        # a whole document
        assert [p["id"] for p in store.load_file(DIE, CFG, "parts.json")["parts"]] == ["p2"] and out["parts"][0]["id"] == "p2"
        assert store.mutate_file(DIE, CFG, "parts.json", lambda d: d) is not None                   # returning the same object is fine
