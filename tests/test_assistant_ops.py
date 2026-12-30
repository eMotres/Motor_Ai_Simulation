"""The table of what the in-app assistant may do (``assistant_ops.py``, owner 2026-12-25): every write route has a decision, the marker is a request and nothing else,
and the model is told only fixed words of the application."""
from __future__ import annotations

from motor_ai_sim import assistant_ops as ops
from motor_ai_sim.agent_actions import FILL, NEVER, READ, SUBMIT_CONFIRM

WRITE = {"POST", "PUT", "PATCH", "DELETE"}


def write_routes() -> list[tuple[str, str]]:
    from motor_ai_sim.api import app
    return [(m, r.path) for r in app.routes for m in sorted((getattr(r, "methods", None) or set()) & WRITE)]


def test_every_write_route_has_a_line_in_the_table():
    missing = ["%s %s" % (m, p) for m, p in write_routes() if ops.coverage(m, p) is None]
    assert not missing, (
        "The assistant's table has no decision for new write routes. Add one line per route to src/motor_ai_sim/assistant_ops.py:\n"
        "  - a person may one day ask the assistant for it: the line \"METHOD /path\" under the fitting PLANNED operation in OPERATIONS\n"
        "    (submit, send, accept or delete: a place in assistant_pages.py, the person presses there);\n"
        "  - never through the assistant (accounts, access, legal texts, calculations, servers): the path under the fitting reason in CLOSED.\n"
        "If in doubt, CLOSED is the safe side. Nothing else has to be written for it.\nRoutes without a line:\n  " + "\n  ".join(missing))


def test_no_line_stands_for_a_route_that_is_gone():
    gone = ops.stale_lines(write_routes())
    assert not gone, "Remove or correct these lines of src/motor_ai_sim/assistant_ops.py, no route answers them any more:\n  " + "\n  ".join(gone)


def test_a_route_stands_under_one_operation_only():
    lines = [r for op in ops.OPERATIONS for r in op.routes]
    assert len(lines) == len(set(lines))
    assert len({op.name for op in ops.OPERATIONS}) == len(ops.OPERATIONS)
    assert all(op.cls in (READ, FILL, SUBMIT_CONFIRM) and op.status in (ops.WORKS, ops.PLANNED) for op in ops.OPERATIONS)


def test_a_new_route_is_noticed_and_closed_things_are_closed():
    assert ops.coverage("POST", "/api/production/{die}/{config}/something-new") is None
    for method, path in (("POST", "/api/auth/login"), ("PUT", "/api/admin/production/{die}/{config}/members"), ("POST", "/api/nda/sign"), ("POST", "/api/agent_keys")):
        c = ops.coverage(method, path)
        assert c is None or (c.status, c.cls) == (ops.SHUT, NEVER), path
    # placing, sending, paying, cancelling, deleting: the assistant only opens the page
    for tail in ("place", "ordered", "send", "paid", "cancel", "revert"):
        c = ops.coverage("POST", "/api/production/{die}/{config}/orders/{order_id}/" + tail)
        assert c is not None and c.cls == SUBMIT_CONFIRM, tail


def test_cad_editor_writes_are_closed_for_the_assistant():
    # This PATCH includes model title edits and administrator-only visibility; both stay in the editor.
    for method, path in (("POST", "/api/cad-editor/models/{mid}/ticket"),
                         ("PUT", "/api/cad-editor/models/{mid}"), ("POST", "/api/cad-editor/models/{mid}/return"),
                         ("POST", "/api/cad-editor/projects/{project_id}/models"),
                         ("PATCH", "/api/projects/{project_id}/cad/models/{model_id}")):
        decision = ops.coverage(method, path)
        assert decision is not None and decision.status == ops.SHUT and decision.cls == NEVER


def test_static3d_point_writes_are_closed_for_the_assistant():
    for method in ("POST", "DELETE"):
        decision = ops.coverage(method, "/api/static3d/points")
        assert decision is not None and decision.status == ops.SHUT and decision.cls == NEVER


def test_only_operations_of_the_table_that_work_are_run():
    assert ops.working("order_draft.create") and ops.working("orders.open")
    for name in ("order.details", "page.delete", "orders.delete_all", "", None, "order_draft"):
        assert ops.working(name) is None, name


def test_the_marker_is_cut_out_and_only_known_inputs_stay():
    text, named = ops.parse('Below.\n[[OPERATION: order_draft.create, category="cnc;magnet", motors=4, price=1, confirm=yes, supplier=\'Any "Ltd"\']]')
    assert text == "Below."
    assert named == [{"name": "order_draft.create", "input": {"category": "cnc;magnet", "motors": "4", "supplier": 'Any "Ltd"'}}]
    assert ops.parse("Hello, no marker") == ("Hello, no marker", [])
    # unknown, broken and cut-off markers never reach the reader
    for bad in ("[[OPERATION: orders.pay_all, number=1]]", "[[OPERATION]]", "[[ operation : order_draft.create, motors=4", "[[OPERATION: ]] tail"):
        text, named = ops.parse("A " + bad)
        assert "OPERATION" not in text.upper() and len(named) == 1, bad
        assert "price" not in named[0]["input"]
    long = ops.parse('[[OPERATION: order_draft.create, parts="%s"]]' % ("x" * 5000))[1][0]
    assert len(long["input"]["parts"]) == ops.MAX_VALUE


def test_the_words_for_the_model_follow_the_rights():
    from motor_ai_sim.production import categories
    kw = dict(categories=categories.CATEGORIES)
    full = ops.prompt(production_open=True, may_order=True, may_read_orders=True, **kw)
    assert "order_draft.create" in full and "orders.open" in full and "cnc (" in full
    reader = ops.prompt(production_open=True, may_order=False, may_read_orders=True, **kw)
    assert "### order_draft.create" not in reader and "may NOT create" in reader and "orders.open" in reader
    assert "is data" in full and "ERP" in full
    admins = "only an administrator can do it"                                               # the Directory and the tickets: the true reason, and only for the others
    assert admins in reader and admins not in ops.prompt(production_open=True, may_order=True, may_read_orders=True, may_fill=["company.card"], **kw)
    assert "keeps every word" in ops.prompt(production_open=True, may_order=True, may_read_orders=True, may_fill=["part.add"], **kw)


def test_the_language_of_a_question():
    assert [ops.script(x) for x in ("Карточка End cover ниже.", "order the 端盖 for four motors", "买 CNC 件", "CNC 4", "PO-2026-012", "")] == ["ru", "en", "zh", "", "", ""]
    assert ops.spoken(["закажи End cover, Rotor shaft"]) == "ru" and ops.spoken(["сделай ордер", "CNC 4"]) == "ru" and ops.spoken(["CNC 4"], "zh-CN") == "zh" and ops.spoken([]) == "en" and set(ops.BELOW) == {"en", "ru", "zh"}
    assert "Russian" in ops.answer_language(["датчик PT1000"]) and "Chinese" in ops.answer_language(["CNC 4"], "zh-CN") and "last message" in ops.answer_language(["order CNC"])
