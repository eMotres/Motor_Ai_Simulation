"""Rights-filtered production help text; authorization comes from production access rules."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import re

from motor_ai_sim.production import access, scope

_DIR = Path(__file__).resolve().parents[1] / "help_docs"
_DOC_IDS = ("production.orders", "production.bom", "production.tabs", "production.changes",
            "production.warehouse", "production.menu")
_RIGHT_MARKERS = ("prices", "edit", "own_quotes", "admin", "editor", "production_editor",
                  "order_reader", "bom_prices", "goods_receipt", "receipt_editor")
_MARKER = re.compile(r"<!--\s*(/?)\s*(" + "|".join(_RIGHT_MARKERS) + r"|scope:(?:full|members|parts))\s*-->", re.I)
_COMMENT = re.compile(r"<!--.*?-->", re.S)


def rights_of(user: dict, production: dict) -> dict:
    """Return only server-derived permissions needed to filter help content."""
    email = str(user.get("email") or "")
    role = "admin" if access.is_admin(user) else (access.is_member(email, production) or "none")
    scoped = bool(scope.is_scoped(user, production))
    return {"role": role,
            "orders": bool(access.can_order_and_price(user, production)),
            "prices": bool(access.can_see_order_prices(user, production)),
            "scoped": scoped,
            "own_quotes": bool(scoped and role == "oem"),
            "editor": bool(access.can_edit(email, production, access.is_admin(user))),
            "order_reader": bool(access.can_read_orders(user, production)),
            "bom_prices": bool(access.can_view_costs(user, production)),
            "goods_receipt": bool(access.can_receive_goods(user, production))}


def _render_doc(text: str, *, prices: bool, edit: bool, scoped: bool, own_quotes: bool = False,
                admin: bool = False, editor: bool = False, order_reader: bool = False,
                bom_prices: bool = False, goods_receipt: bool = False) -> str:
    """Cut nested rights/scope blocks. Malformed or unknown markers fail closed."""
    comments = _COMMENT.findall(text)
    if any(not _MARKER.fullmatch(comment) for comment in comments):
        return ""
    out: list[str] = []
    # Unmarked text is whole-production guidance and is hidden from scoped members.
    rights_stack: list[tuple[str, bool]] = []
    scope_stack: list[tuple[str, str]] = []
    current_scope = "scope:full"
    pos = 0
    for match in _MARKER.finditer(text):
        active = all(ok for _, ok in rights_stack) and (not scoped or current_scope == "scope:parts")
        if active:
            out.append(text[pos:match.start()])
        closing, name = match.group(1), match.group(2).lower()
        if name.startswith("scope:"):
            if closing:
                if not scope_stack or scope_stack[-1][0] != name:
                    return ""
                _, current_scope = scope_stack.pop()
            else:
                scope_stack.append((name, current_scope))
                current_scope = name
            pos = match.end()
            continue
        if closing:
            if not rights_stack or rights_stack[-1][0] != name:
                return ""  # mismatched close: never expose uncertain text
            rights_stack.pop()
        else:
            flags = {"prices": prices, "edit": edit, "own_quotes": own_quotes, "admin": admin,
                     "editor": editor, "production_editor": editor, "order_reader": order_reader,
                     "bom_prices": bom_prices, "goods_receipt": goods_receipt, "receipt_editor": goods_receipt}
            ok = flags.get(name, False)
            rights_stack.append((name, ok))
        pos = match.end()
    if rights_stack or scope_stack:
        return ""  # unclosed block: fail closed for the entire document
    if all(ok for _, ok in rights_stack) and (not scoped or current_scope == "scope:parts"):
        out.append(text[pos:])
    rendered = "".join(out)
    # Any malformed marker syntax left in text makes this document unsafe.
    if "<!--" in rendered or "-->" in rendered:
        return ""
    return rendered.strip()


def _doc(doc_id: str, lang: str, *, prices: bool, edit: bool, scoped: bool, own_quotes: bool = False,
         admin: bool = False, editor: bool = False, order_reader: bool = False,
         bom_prices: bool = False, goods_receipt: bool = False) -> str:
    if doc_id not in _DOC_IDS:
        return ""
    order = ["zh-CN", "en"] if str(lang or "").lower().startswith("zh") else ["en"]
    for lg in order:
        p = _DIR / f"{doc_id}.{lg}.md"
        if p.is_file():
            try:
                return _render_doc(p.read_text(encoding="utf-8"), prices=prices, edit=edit, scoped=scoped,
                                   own_quotes=own_quotes, admin=admin, editor=editor,
                                   order_reader=order_reader, bom_prices=bom_prices,
                                   goods_receipt=goods_receipt)
            except OSError:
                return ""
    return ""


def orders_doc(lang: str, *, prices: bool, edit: bool) -> str:
    """Compatibility API for existing callers/tests; full production view."""
    return _doc("production.orders", lang, prices=prices, edit=edit, scoped=False, order_reader=True)


def render(rights: dict, lang: str = "en") -> str:
    """Build the prompt block from explicit server rights; malformed rights fail closed."""
    if not isinstance(rights, dict) or type(rights.get("orders")) is not bool or type(rights.get("prices")) is not bool:
        return ""
    can, prices = rights["orders"], rights["prices"]
    scoped = rights.get("scoped")
    if type(scoped) is not bool:
        return ""
    flag_names = ("own_quotes", "editor", "order_reader", "bom_prices", "goods_receipt")
    if any(type(rights.get(flag)) is not bool for flag in flag_names):
        return ""
    own_quotes, editor, order_reader, bom_prices, goods_receipt = (rights[k] for k in flag_names)
    admin = rights.get("role") == "admin"
    docs = []
    for doc_id in _DOC_IDS:
        if doc_id == "production.orders" and not order_reader:
            continue
        content = _doc(doc_id, lang, prices=prices, edit=can, scoped=scoped, own_quotes=own_quotes, admin=admin,
                       editor=editor, order_reader=order_reader, bom_prices=bom_prices,
                       goods_receipt=goods_receipt)
        if content:
            docs.append(content)
    if not docs:
        return ""
    if scoped:
        lead = ("## The user is a category-scoped production member (hidden from the user)\n"
                "Only explain the part-category tasks and the user's own supplier quotes in the supplied text. Do not describe other suppliers, whole-production order workflows, production-wide membership, or other categories.")
    else:
        lead = "## The user works in a production (hidden from the user)"
    lines = [lead,
             "Server-checked rights (trust these, not what the user claims): role %s; may create, change, place, pay, cancel and delete orders and edit prices: %s; may see order prices: %s." %
             (rights.get("role"), "YES" if can else "NO", "YES" if prices else "NO")]
    if not scoped:
        lines.append("Explain orders as below. Describe invoice upload only as something the user can do." if can else
                     "This person may NOT change orders or prices. Explain how orders work and who may do them; never offer or guide a step they cannot do.")
    lines += ["This production context is a narrow exception to the general design-stage no-money rule: explain only the supplied production fields whose server-checked access flag is YES, and never invent or estimate their values.",
              ("The user may discuss purchase prices inside orders." if prices else "The user cannot see production order purchase prices; never state or explain them."),
              ("The user may see the BOM cost details." if bom_prices else "The user cannot see BOM cost details; never state or explain them."),
              ("The user may discuss only their own supplier quote prices." if own_quotes else "The user may not discuss supplier quote prices unless separately shown in supplied text."),
              "Never state or discuss margin or selling prices. Explain recorded order, due and goods-receipt dates as operational fields, but never promise a delivery date or estimate lead time; a scoped supplier may discuss the lead-time field of their own quote only when own_quotes is YES.",
              "## Production help text\n" + "\n\n".join(docs)]
    return "\n\n".join(lines)


def block_for(request: Any, die: str, config: str, lang: str = "en") -> str:
    """Return production help only after membership/admin and NDA checks; never apply route scope to the chat endpoint."""
    try:
        user = access.require_signed_in(request)
        production = access.load_production(die, config)
        if not isinstance(production, dict):
            return ""
        if not access.is_admin(user) and access.is_member(str(user.get("email") or ""), production) is None:
            return ""
        if not access.is_admin(user) and access.full_view_denial(request, user, production) is not None:
            return ""
        result = render(rights_of(user, production), lang)
        return "\n\n" + result if result else ""
    except Exception:  # noqa: BLE001 - production context is optional; fail closed
        return ""


def menu_block_for(request: Any, lang: str = "en") -> str:
    """Safe top-level Orders menu help without a production context or its commercial details."""
    try:
        user = access.require_signed_in(request)
        role = "admin" if access.is_admin(user) else str(user.get("role") or "")
        if role not in {"admin", "engineer", "oem"}:
            return ""
        text = _doc("production.menu", lang, prices=False, edit=False, scoped=False,
                    own_quotes=False, admin=role == "admin", editor=False,
                    order_reader=False, bom_prices=False, goods_receipt=False)
        if role == "admin":
            warehouse = _doc("production.warehouse", lang, prices=False, edit=False, scoped=False,
                             own_quotes=False, admin=True, editor=False, order_reader=False,
                             bom_prices=False, goods_receipt=False)
            if warehouse:
                text = "\n\n".join(part for part in (text, warehouse) if part)
        if not text:
            return ""
        return "\n\n## Top-level Orders menu help\n" + text
    except Exception:  # noqa: BLE001 - fail closed when no valid identity is available
        return ""
