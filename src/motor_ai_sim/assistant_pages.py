"""The places the assistant can open for a person (owner 2026-12-25): everything a person presses himself - publish, submit, confirm, upload, delete.

``page.open`` only OPENS the place; the button there is pressed by the person, with the rights and the checks of that page.  The model names an id of this table, never
an address.  Who is offered a place is decided by the server (``production.assistant_open``); ``right`` below is the name of that rule.

The labels a person reads on the card are the texts of the page itself: ``web/src/lib/assistantPages.ts`` holds the same ids with their locale keys, and
``tests/test_assistant_pages.py`` compares the two.  Not here, and not by accident: publishing a motor, roles and members, accounts, keys, legal texts."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

PRODUCTION = "/api/production/{die}/{config}"


@dataclass(frozen=True)
class Place:
    id: str
    where: str                    # "production" | "project" | "admin" (a section) | "app" (a tab)
    view: str                     # the tab / view / section; "" = the production or the project itself, "new" = the form of a new project
    right: str
    words: str                    # what the person finds there, for the model
    routes: tuple[str, ...] = ()  # the writes whose button stands there


def _routes(text: str) -> tuple[str, ...]:
    out = []
    for line in filter(None, (x.strip() for x in text.splitlines())):
        methods, path = line.split(None, 1)
        out += ["%s %s" % (m, path.replace("~", PRODUCTION, 1)) for m in methods.split(",")]
    return tuple(out)


def _place(id: str, where: str, view: str, right: str, words: str, routes: str = "") -> Place:
    return Place(id, where, view, right, words, _routes(routes))


PLACES: tuple[Place, ...] = (
    # ── a production ────────────────────────────────────────────────────────────────────────────────────────────────────────────
    _place("bom", "production", "bom", "member", "the BOM: the list of parts, the page of a part with its files", """
           PUT ~/bom
           POST ~/parts/relink"""),
    _place("part_add", "production", "bom", "edit", "add a new part"),
    _place("part_delete", "production", "bom", "edit", "delete a part, remove the rows that are no longer in the BOM", """
           DELETE ~/parts/{part_id}
           POST ~/bom/remove-missing"""),
    _place("bom_excel", "production", "bom", "edit", "upload the BOM as an Excel file", "POST ~/bom/import"),
    _place("invoice", "production", "bom", "orders", "read in a supplier's invoice and confirm or discard its prices", """
           POST ~/invoices/{doc_id}/read
           POST ~/invoices/{proposal_id}/confirm
           POST ~/invoices/{proposal_id}/discard"""),
    _place("shop_orders", "production", "orders", "orders", "the purchases recorded from a shop: cancel one, correct one"),
    _place("order_suppliers", "production", "bom", "orders", "add or remove a manufacturer of the production", """
           POST ~/order/suppliers
           DELETE ~/order/suppliers/{company_id}"""),
    _place("order_quotations", "production", "orders", "orders", "the quotation files of the suppliers: upload, confirm", """
           POST ~/orders/{order_id}/quotations
           POST ~/orders/{order_id}/quotations/{import_id}/confirm"""),
    _place("quotes", "production", "quotes", "orders", "compare the quotes of the suppliers, take the prices of one over into the costs", "POST ~/offers/{offer_id}/copy-to-costs"),
    _place("documents", "production", "documents", "member", "the files of the production: upload a file, put the replaced ones into the archive", """
           POST ~/documents
           POST ~/documents/archive-replaced"""),
    _place("document_site", "production", "documents", "admin", "show a file on the public site or take it off", """
           PUT ~/documents/{doc_id}/public
           DELETE ~/documents/{doc_id}/public"""),
    _place("changes", "production", "changes", "member", "the revisions: publish a revision, acknowledge a revision", """
           POST ~/revisions
           POST ~/revisions/{rev_number}/ack"""),
    _place("confirmations", "production", "", "member", "answer the questions that wait for a confirmation", "POST ~/confirmations/answer"),
    _place("timeline", "production", "timeline", "member", "the schedule"),
    _place("baseline", "production", "timeline", "edit", "freeze the baseline of the schedule", "POST ~/schedule/baseline"),
    _place("assembly", "production", "assembly", "member", "the assembly steps and work instructions: write or change a step, start from a template", """
           PUT ~/process
           PUT ~/assembly_process
           POST ~/assembly_process/template"""),
    _place("checklist", "production", "checklist", "member", "the checklist, upload the evidence of an item"),
    _place("tests", "production", "tests", "member", "the tests of the motor: add a load, free-run or thermal test, correct a test, show the tests to the customer", """
           PUT /api/motor-tests/{die}/{config}/tests/{test_id}
           PATCH /api/motor-tests/{die}/{config}/settings"""),
    _place("test_delete", "production", "tests", "edit", "delete a test", "DELETE /api/motor-tests/{die}/{config}/tests/{test_id}"),
    _place("discussion", "production", "discussion", "member", "the discussion of the production: answer, reject a remark with a reason, show a discussion to the customer", "PATCH ~/threads/{thread_id}"),
    _place("model3d", "production", "3d", "member", "the 3D model of the motor, to turn and zoom"),
    _place("tooling", "production", "tooling", "tooling", "the tooling list"),
    _place("production_specification", "production", "specification", "motor", "the specification of the motor in the production, the rows of its test sheet", "PUT ~/motor_test_sheet/settings"),
    _place("production_certification", "production", "certification", "member", "the certification of the production"),
    _place("lifecycle", "production", "", "admin", "the state of the production: prepared, in production, finished", "PUT /api/production-lifecycle"),
    # ── a project ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
    _place("project_new", "project", "new", "signed_in", "start a new project with the specification of a new motor"),
    _place("project_specification", "project", "specification", "view", "read the specification of the project"),
    _place("specification_submit", "project", "specification", "specification", "answer and submit the specification", "POST /api/projects/{project_id}/spec/submit"),
    _place("project_motors", "project", "motors", "motors", "the motors of the project: add one, order one", """
           POST /api/projects/{project_id}/motors
           POST /api/projects/{project_id}/order-requests"""),
    _place("motor_unlink", "project", "motors", "motors_admin", "unlink a motor from the project", "DELETE /api/projects/{project_id}/motors"),
    _place("motor_revisions", "project", "motors", "motors_staff", "assign the first revision of a motor, start a new revision", """
           POST /api/motor-revisions/assign
           POST /api/motor-revisions/{lineage}/new"""),
    _place("project_documents", "project", "documents", "view", "the files of the project, upload a file", "POST /api/projects/{project_id}/documents"),
    _place("documents_release", "project", "documents", "editor", "make a release of the documents the current one", "PUT /api/projects/{project_id}/documents/release"),
    _place("project_cover", "project", "documents", "editor", "choose or remove the cover picture of the project", "PUT,DELETE /api/projects/{project_id}/cover"),
    _place("project_messages", "project", "messages", "view", "the messages of the project: answer, mark one as resolved", "POST /api/projects/{project_id}/thread/{message_id}/resolve"),
    _place("project_production", "project", "production", "production", "the productions of the project"),
    _place("production_link", "project", "production", "production_link", "link a production to the project or unlink it", "POST,DELETE /api/projects/{project_id}/productions/link"),
    _place("agent_changes", "project", "", "motor_project", "the edits an agent prepared for the project: accept, confirm or reject them", """
           POST /api/projects/{project_id}/agent-pending/{action_id}/confirm
           POST /api/projects/{project_id}/agent-pending/{action_id}/reject"""),
    _place("contract", "project", "contract", "contract", "the contract of the project: its files, its state, confirm or reject", """
           POST /api/projects/{project_id}/contract/files
           PATCH /api/projects/{project_id}/contract/files/{file_id}
           POST /api/projects/{project_id}/contract/confirm
           POST /api/projects/{project_id}/contract/reject
           POST /api/projects/{project_id}/contract/status"""),
    _place("project_certification", "project", "certification", "certification", "the certification of the project: its state, upload or remove a file", """
           PUT /api/projects/{project_id}/certification
           POST /api/projects/{project_id}/certification/files
           DELETE /api/projects/{project_id}/certification/files/{file_id}
           PUT /api/certification/standards"""),
    _place("quote", "project", "quote", "quote", "read the quote of the project"),
    _place("project_model3d", "project", "model3d", "view", "the 3D models of the project: turn and zoom, upload one", """
           POST /api/projects/{project_id}/model3d
           PATCH /api/projects/{project_id}/model3d/{model_id}"""),
    _place("project_schemas", "project", "schemas", "view", "the diagrams of the project: blocks and links between them, zoom, open a part, edit and save a version, save as picture", """
           PUT /api/projects/{project_id}/schemas/{schema_id}
           PATCH /api/projects/{project_id}/schemas/{schema_id}"""),
    _place("project_strength", "project", "strength", "view", "the strength runs of the project: stress, safety factor and natural frequencies of a part, the report as PDF"),
    _place("cost_share", "project", "cost", "admin", "the cost estimate of the project: fill it in, share it with the customer or take it back", """
           PUT /api/admin/projects/{project_id}/cost-estimate
           POST /api/admin/projects/{project_id}/cost-estimate/snapshot
           POST /api/admin/projects/{project_id}/cost-estimate/suggest
           POST /api/admin/projects/{project_id}/cost-estimate/suggestions
           POST /api/admin/projects/{project_id}/cost-estimate/share
           DELETE /api/admin/projects/{project_id}/cost-estimate/share"""),
    # ── Admin ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
    _place("companies", "admin", "directory", "admin", "companies: upload or delete a file, delete a company; people: confirm, end or delete an affiliation", """
           POST /api/admin/directory/companies/{company_id}/documents
           PATCH /api/admin/directory/companies/{company_id}/documents/{doc_id}
           DELETE /api/admin/directory/companies/{company_id}
           DELETE /api/admin/directory/companies/{company_id}/documents/{doc_id}
           POST /api/admin/directory/affiliations/{affiliation_id}/confirm
           POST /api/admin/directory/affiliations/{affiliation_id}/end
           DELETE /api/admin/directory/affiliations/{affiliation_id}"""),
    _place("digests", "admin", "digests", "admin", "the digests: make, send or discard one", """
           PUT /api/digest/settings/production/{die}/{config}
           PUT /api/digest/settings/project/{project_id}
           POST /api/admin/digests/{draft_id}/send
           POST /api/admin/digests/{draft_id}/discard
           POST /api/admin/digests/run"""),
    _place("notices", "admin", "mailing", "admin", "the notices to the users: publish or withdraw one", """
           POST /api/notices/admin
           POST /api/notices/admin/{nid}/withdraw"""),
    _place("support_requests", "admin", "signups", "admin", "the requests of visitors: change the state of one, delete one", "PATCH,DELETE /api/admin/support/requests/{request_id}"),
    _place("agent_drafts", "admin", "agentActivity", "admin", "the drafts of all agents: delete one", "DELETE /api/admin/agent_designs/{design_id}"),
    _place("decisions", "admin", "motorOverview", "admin", "the questions that wait for a decision of the owner", "POST /api/owner-queue/items/{iid}/answer"),
    # ── the tabs of the application ─────────────────────────────────────────────────────────────────────────────────────────────
    _place("catalog", "app", "motors", "signed_in", "the motors of the catalogue"),
    _place("my_motors", "app", "motors", "signed_in", "my own motors: copy a motor, rename or delete a copy", """
           POST /api/my_motors/duplicate
           PATCH,DELETE /api/my_motors/{motor_id}"""),
    _place("configure", "app", "compare", "signed_in", "Configure: choose a motor for a duty; my drafts made by an agent: change, revert or delete one", """
           PATCH,DELETE /api/agent_designs/{design_id}
           POST /api/agent_designs/{design_id}/revert"""),
    _place("projects", "app", "development", "signed_in", "the list of my projects"),
    _place("productions", "app", "production", "producer", "the list of the productions"),
    _place("designer", "app", "designer", "designer", "the design assistant: start a conversation, delete one", """
           POST /api/design-agent/conversations
           POST /api/design-agent/conversations/{cid}/messages
           DELETE /api/design-agent/conversations/{cid}"""),
    _place("materials", "app", "materials", "engineer", "the library of materials"),
    _place("simulation", "app", "simulation", "solve", "the electromagnetic simulation; keep the motor as a new one of my own; load or delete an entry of the history", """
           POST /api/presets
           POST /api/history/{key}/load
           DELETE /api/history/{key}"""),
    _place("saved_simulations", "app", "comparePoints", "engineer", "compare saved simulations: save, rename, delete one", """
           POST /api/sims/saved
           PATCH /api/sims/saved/{sim_id}
           DELETE /api/sims/saved
           DELETE /api/sims/saved/{sim_id}"""),
    _place("gears", "app", "gears", "engineer", "the gearboxes: save, delete or restore one", """
           POST /api/gears/boxes
           PUT /api/gears/boxes/{rid}
           DELETE /api/gears/boxes/{rid}
           POST /api/gears/boxes/{rid}/restore"""),
    _place("propellers", "app", "propellers", "solve", "the propellers: save or delete a design draft", "PUT,DELETE /api/propellers/design/drafts/{name}"),
    _place("schemas", "app", "schemas", "solve", "the block schemas: save or delete one", "PUT,DELETE /api/system/graphs/{name}"),
)
BY_ID: dict[str, Place] = {p.id: p for p in PLACES}
ROUTES: tuple[str, ...] = tuple(r for p in PLACES for r in p.routes)


def place(id: object) -> Optional[Place]:
    return BY_ID.get(str(id or "").strip().lower())


# A page that shows the thing, the place where it is changed, and what is said of the page to a person who does not get that second place.
_LOOK = {"project_production": ("production_link", "link or unlink one"), "project_motors": ("motor_unlink", "unlink one"), "productions": ("lifecycle", "change the state of one")}


def words(ids: Iterable[str]) -> str:
    """The list for the model, in the order of the table."""
    ids = set(ids)
    out = []
    for p in PLACES:
        if p.id in ids:
            act, what = _LOOK.get(p.id, (p.id, ""))
            out.append("- %s: %s%s" % (p.id, p.words, "" if act in ids else " (only to look at: this account cannot %s here)" % what))
    return "\n".join(out)
