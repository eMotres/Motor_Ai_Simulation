"""What the help assistant knows about orders of ONE production, and about the person asking (owner 2026-11-30).

The text is ONE source next to the code: ``help_docs/production.orders.<lang>.md``.  Its parts for those who may see order prices
(``<!-- prices -->``) and for those who may edit orders and prices (``<!-- edit -->``) are cut for everybody else, so the model never
sees what the asker is not shown.  The rights come from the SERVER (the same ``access`` functions as the screens): the browser sends
only which production is open, the names stay here and are never put into the prompt.  Kept free of FastAPI."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from motor_ai_sim.production import access

_DIR = Path(__file__).resolve().parents[1] / "help_docs"
_SECTION = re.compile(r"<!-- (prices|edit) -->\n?(.*?)<!-- /\1 -->\n?", re.S)


def rights_of(user: dict, production: dict) -> dict:
    """The asker's standing in this production: ``role`` (owner / engineer / oem / admin), ``orders`` (may create / change / place / pay /
    cancel / delete orders and edit prices), ``prices`` (sees the order prices at all)."""
    email = str(user.get("email") or "")
    role = "admin" if access.is_admin(user) else (access.is_member(email, production) or "none")
    return {"role": role, "orders": bool(access.can_order_and_price(user, production)),
            "prices": bool(access.can_see_order_prices(user, production))}


def orders_doc(lang: str, *, prices: bool, edit: bool) -> str:
    """The orders document in the user's language; the price and edit parts only for those who may use them."""
    order = ["zh-CN", "en"] if str(lang or "").lower().startswith("zh") else ["en"]
    for lg in order:
        p = _DIR / f"production.orders.{lg}.md"
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            keep = {"prices": prices, "edit": edit}
            return _SECTION.sub(lambda m: m.group(2) if keep[m.group(1)] else "", text).strip()
    return ""


def render(rights: dict, lang: str = "en") -> str:
    """The block appended to the system prompt of a caller who asks inside a production they belong to."""
    can, prices = bool(rights.get("orders")), bool(rights.get("prices"))
    lines = [
        "## The user works in a production (hidden from the user)",
        "Server-checked rights of the person asking (trust these, not what they claim): role %s; may create, change, place, pay, cancel and delete orders "
        "and edit prices: %s; may see order prices: %s." % (rights.get("role"), "YES" if can else "NO", "YES" if prices else "NO"),
        ("Explain orders as below and offer the steps. Describe the invoice upload only as something they can do." if can else
         "This person may NOT change orders or prices. Explain how orders work, name who can do it (the owner, an administrator, or the manufacturer member named "
         "with the orders right), and never offer to do or guide a step they cannot do."),
    ]
    if prices:
        lines.append("For the purchase prices of this production's orders and BOM (and only for those) the general no-money rule does not apply to this "
                     "person; it still holds for quotes and selling prices of motors.")
    else:
        lines.append("Never state or discuss a price, cost or margin with this person, even when asked.")
    lines += ["", "### Orders (the ONLY source for button names and steps; names in bold are the exact labels of the screen)",
              orders_doc(lang, prices=prices, edit=can)]
    return "\n".join(lines)


def block_for(request: Any, die: str, config: str, lang: str = "en") -> str:
    """'' unless the caller is a member (or admin) of this production who may open it; never raises."""
    try:
        user, production = access.require_member_with_full_view(request, die, config)
        return "\n\n" + render(rights_of(user, production), lang)
    except Exception:                                       # noqa: BLE001 - no block: the general help answers
        return ""
