"""The assistant prepares purchasing data (owner 2026-12-25): a new part, the price of a part, the cost of the assembly, the prices of an order, a purchase made in a shop and
its state, a correction of the stock.  Rules as in ``assistant_fields``: ONE kind of card shows was -> now, the person's press writes it through the function of the page.
Nothing is ordered or paid here: a shop order is a record of what the person bought."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Optional

from motor_ai_sim import assistant_day, assistant_ops as ops
from motor_ai_sim.production import (access, assistant_fields as AF, assistant_orders as AO, assistant_receipts as AR, assistant_words, categories, costs_write, models, order as O, order_bom,
                                     order_flow as F, shop_orders as S, stock as ST, store)
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused

KINDS = {"made": ("Made", "自制"), "purchased": ("Purchased", "外购"), "consumable": ("Consumable", "耗材")}
SHOP_STATES = {"ordered": ("Ordered", "已下单"), "shipped": ("Shipped", "已发货"), "partly_received": ("Partly received", "部分到货"), "received": ("Received", "已到货"),
               "cancelled": ("Cancelled", "已取消")}
SHOP_DONE = ("received", "cancelled")
PART_LISTS = {"": ("Motor BOM", "电机 BOM"), "tooling": ("Tooling", "工装")}
SIGNS = {"RMB": "CNY", "YUAN": "CNY", "¥": "CNY", "￥": "CNY", "元": "CNY", "人民币": "CNY", "€": "EUR", "EURO": "EUR", "EUROS": "EUR", "$": "USD", "DOLLAR": "USD", "DOLLARS": "USD"}
#: a word of the person that is NOT a part of the BOM (a button of the card)
AS_SAID = "text:"
AF.FIELDS.update({
    "kind": ("Kind", "类型"), "list": ("List", "清单"), "price": ("Price per piece", "单价"), "line_price": ("Price of the line", "整行价格"),
    "amount": ("Assembly cost per motor", "每台装配费用"), "shop": ("Shop", "商城"), "shop_order_number": ("Shop's order number", "商城订单号"), "ordered_on": ("Ordered on", "下单日期"),
    "received_on": ("Received on", "到货日期"), "currency": ("Currency", "币种"), "goods": ("Bought", "采购"), "shipping": ("Shipping", "运费"), "state": ("State", "状态"), "count": ("In stock", "库存"),
    "location": ("Location", "位置")})


# ── reading money ────────────────────────────────────────────────────────────

def _price(raw: str, field: str, zero: bool = False) -> tuple[float, str]:
    """``(amount, currency or "")``: ``12.5``, ``12,5``, ``€12.5``, ``12.5 USD``.  ``12,500`` may be twelve and a half or twelve thousand: it is not guessed."""
    said = "".join(raw.split())
    m = re.fullmatch(r"([^\d.,+-]*)(\d{1,9}(?:[.,]\d{1,4})?)([^\d.,+-]*)", said)
    if not m or re.fullmatch(r"\d{1,3},\d{3}", m.group(2)) and not m.group(2).startswith("0,") or (m.group(1) and m.group(3)):
        raise Refused("bad_number", field=field, value=raw.strip()[:40])
    value, sign = float(m.group(2).replace(",", ".")), m.group(1) or m.group(3)
    if not value and not zero:
        raise Refused("bad_number", field=field, value=raw.strip()[:40])
    return value, _code(sign, models.CURRENCIES + S.CURRENCIES) if sign else ""


def _code(raw: str, known: Iterable[str]) -> str:
    code = raw.strip().upper()
    code = SIGNS.get(code, code)
    if code not in known:
        raise Refused("bad_number", field="currency", value=raw.strip()[:40])
    return code


def _one_currency(given: dict, seen: Iterable[str], known: Iterable[str]) -> str:
    """The currency said for all of it or written beside the amounts; "" when none was said.  Two different ones are not guessed."""
    said = {_code(x, known) for x in (given.get("currency", ""), *seen) if x.strip()}
    if len(said) > 1:
        raise Refused("two_currencies", value=", ".join(sorted(said)))
    return said.pop() if said else ""


def _cost(value: Any, currency: str) -> str:
    return "" if value is None else ("%.4f" % value).rstrip("0").rstrip(".") + " " + currency


def _entries(raw: Any) -> list[tuple[str, str]]:
    """``shaft=12.5; cover=3`` as ``[(word, what stands after "=")]``.  A comma between two digits belongs to the number."""
    out = []
    if len(str(raw or "")) >= ops.most("goods"):                         # it reached this place cut off
        raise Refused("too_long", field="goods", value=str(ops.most("goods") - 1))
    for said in re.split(r"[;\n]|,(?!\d)", str(raw or "")):
        word, _eq, rest = said.partition("=")
        if word.strip():
            out.append((word.strip(), rest.strip()))
    return out


def _again(given: dict, key: str, entries: list[tuple[str, str]], i: int, word: str) -> dict:
    """The same request with entry ``i`` named exactly."""
    said = [(word, tail) if n == i else (w, tail) for n, (w, tail) in enumerate(entries)]
    return {**given, key: ";".join(w + ("=" + tail if tail else "") for w, tail in said)}


def _write(step: Callable, *args: Any) -> Any:
    """The save of a page, its refusals with their own words and codes."""
    try:
        return step(*args)
    except O.OrderError:
        raise
    except (S.ShopOrderError, ST.StockError) as exc:
        raise O.OrderError(exc.code, str(exc), status=exc.status)
    except ValueError as exc:                                            # the price belongs to an order, a line without a quantity
        raise O.OrderError(getattr(exc, "code", "not_saved"), str(exc), status=409)


# ── a new part ───────────────────────────────────────────────────────────────

#: what is bought, and what is used up, by its name; the parts the workshop makes are ``categories.proposal`` of a made part
_BOUGHT = re.compile(r"\b(bearings?|cables?|wires?|connectors?|plugs?|sockets?|terminals?|sensors?|thermistors?|thermocouples?|encoders?|resolvers?|seals?|o-?rings?|gaskets?|springs?"
                     r"|(retaining|snap|lock|locking) rings?|keys?|pins?|fans?|hoses?|glands?|inserts?|clamps?)\b|轴承|电缆|导线|接头|连接器|端子|传感器|热敏电阻|热电偶|编码器|油封|密封圈|弹簧|平键|风扇|软管", re.I)
_USED_UP = re.compile(r"\b(glues?|adhesives?|loctite|threadlockers?|grease|lubricants?|oil|varnish|epoxy|sealants?|thermal paste|potting( compound)?|tapes?|solder|cleaner)\b|胶水|胶带|润滑脂|润滑油|清漆|灌封胶|密封胶|导热膏|焊锡", re.I)
_NO_CAP = re.compile(r"\bcap\s+(?=head|screws?|bolts?)|\b(retaining|snap|lock|locking|o)[\s-]?rings?\b|轴承", re.I)      # "socket cap screw" is no cap, 轴承 no 轴
KIND_OF = {"magnet": "purchased", "fastener": "purchased", "cnc": "made", "lamination": "made", "coil": "made", "copper_plate": "made", "fr4_insulation": "made", "print3d": "made"}


def _kind(category: Optional[str], name: dict, material: dict) -> str:
    """Made, purchased or used up, when the person did not say it: from the category, else from the name.  "" when the name says nothing or two things
    ("bearing housing"): then the card asks."""
    if category in KIND_OF:
        return KIND_OF[category]
    said = name.get("en") or name.get("zh") or ""
    plain, found = _NO_CAP.sub("", said), set()
    if _USED_UP.search(said):
        found.add("consumable")
    if _BOUGHT.search(said) or KIND_OF.get(categories.proposal({"name": said, "kind": "purchased"})[0]) == "purchased":
        found.add("purchased")
    if categories.named_machined(plain) or KIND_OF.get(categories.proposal({"name": plain, "kind": "made", **({} if found else {"material_i18n": material})})[0]) == "made":
        found.add("made")
    return found.pop() if len(found) == 1 else ""


def _same_name(bom: AO._Bom, name: str) -> list[str]:
    return [pid for pid in bom.parts if AO._hit(name, bom.name(pid).values()) == 2]


def add(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = AF._here(request, user, production, given, "part.add")
    bom = AO._Bom(production["die"], production["config"])
    texts = {k: AF._text(given, k, most) or "" for k, most in (("name", 120), ("material", 200), ("spec", 400), ("coating", 200))}
    if not texts["name"]:
        raise Refused("name_missing")
    there = _same_name(bom, texts["name"])
    if there:
        raise Refused("part_exists", names=[bom.name(p) for p in there])
    said = AF._class_said(given)
    category = said.get("category")
    kind, qty = AF._one_of(given, "kind", KINDS), AF._whole_number(given, "qty", 1, O.MAX_QTY) or 1
    where = "tooling" if AF._one_of(given, "list", {"bom": ("Motor BOM", "电机 BOM"), "tooling": ("Tooling", "工装")}) == "tooling" else ""
    names = assistant_words.both(texts)
    there = _same_name(bom, names["name"]["en"]) if assistant_words.foreign(texts["name"]) else []
    if there:
        raise Refused("part_exists", names=[bom.name(p) for p in there])
    kind = kind or _kind(category, names["name"], names["material"])
    if not kind:                                                      # never a guess that looks like an answer
        raise Choose("kind", [{"label": AF._pair(pair), "input": {**given, "kind": k}} for k, pair in KINDS.items()], word=names["name"]["en"] or texts["name"])
    body: dict[str, Any] = {"name": AF._sent("name", names["name"]), "category": category, "kind": kind, "qty_per_motor": qty,
                            **{k + "_i18n": names[k] for k in ("material", "spec") if texts[k]}, **({"coating": names["coating"]} if texts["coating"] else {})}
    if said.get("thickness_mm") is not None:
        body["thickness_mm"] = said["thickness_mm"]
        if categories.describe({**body, "name": names["name"]})["effective"] not in ("copper_plate", "fr4_insulation"):
            raise Refused("thickness_here", names=[names["name"]])
    rows = [AF._row(names["name"], k, "", now) for k, now in (("kind", AF._pair(KINDS[body["kind"]])), ("list", AF._pair(PART_LISTS[where])), ("category", AO._label(category) if category else None),
            ("material", names["material"]), ("spec", names["spec"]), ("coating", names["coating"]), ("thickness_mm", body.get("thickness_mm")), ("qty_per_motor", qty)) if any(AF._two(now).values())]
    return AF._card(user, production, sid, "part.add", rows, {"list": where, "part": body, "said": names["name"]["en"] or texts["name"]})


def _save_new(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> str:
    from motor_ai_sim.production import routes as R
    AF._same(_same_name(AO._Bom(die, config), body["said"]), [])
    return R.add_part(user, production, die, config, body["list"], body["part"], via)["id"]


# ── the price of a part, the cost of the assembly ────────────────────────────

def _priced(die: str, config: str, tooling: bool) -> dict:
    return store.load_file(die, config, costs_write.cost_file(tooling)) or {}


def _kept(costs: dict, pid: str) -> dict:
    row = next((r for r in costs.get("rows") or [] if isinstance(r, dict) and str(r.get("part_id")) == pid), {})
    return {"unit_price": row.get("unit_price"), "currency": row.get("currency") or ""}


def price(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = AF._here(request, user, production, given, "part.price")
    if "price" not in given:
        raise Refused("nothing_said")
    die, config = production["die"], production["config"]
    bom, (value, sign) = AO._Bom(die, config), _price(given["price"], "price")
    said = _one_currency(given, [sign], models.CURRENCIES)
    pids, left = AF._parts(bom, given)
    rows, new = [], []
    for pid in pids:
        where = next((n for n in AO.LISTS if pid in bom.rows[n]), None)
        if where is None or bom.assembly(pid):
            raise Refused("no_price_here", names=[bom.name(pid)])
        held = order_bom.locks(die, config, bool(where)).get(pid)
        if held:
            raise Refused("price_in_order", names=[bom.name(pid)], value=str(held.get("number") or ""))
        costs, row, per = _priced(die, config, bool(where)), bom.rows[where][pid], bom.per(where, pid)
        whole = not where and models.is_per_order(row)                   # its price is the price of the whole line
        if not where and not per:
            raise Refused("no_quantity_price", names=[bom.name(pid)])
        was = _kept(costs, pid)
        before = was["unit_price"] if whole else costs_write.piece_of(was, per, bool(where))
        currency = said or was["currency"] or costs_write.sheet_currency(costs)
        if before == value and was["currency"] == currency:
            continue
        rows.append(AF._row(bom.name(pid), "line_price" if whole else "price", _cost(before, was["currency"]), _cost(value, currency)))
        new.append({"list": where, "was": was, "per": per, "item": {"part_id": pid, "unit_price" if whole else "piece_price": value, "currency": currency}})
    return AF._card(user, production, sid, "part.price", rows, {"new": new}, item=pids[0] if len(pids) == 1 else "", left=left)


def _save_price(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    bom, costs = AO._Bom(die, config), {n: _priced(die, config, bool(n)) for n in AO.LISTS}
    for x in body["new"]:
        pid = x["item"]["part_id"]
        AF._same([_kept(costs[x["list"]], pid), bom.per(x["list"], pid)] if pid in bom.rows[x["list"]] else None, [x["was"], x["per"]])
    for where in AO.LISTS:                                               # both lists are asked before the first one is written
        _write(order_bom.refuse_locked, die, config, bool(where), [x["item"]["part_id"] for x in body["new"] if x["list"] == where])
    for where in AO.LISTS:
        items = [x["item"] for x in body["new"] if x["list"] == where]
        if items:
            _write(R.write_piece_prices, user, die, config, bool(where), items, via)


def _assembly_now(costs: dict) -> dict:
    now = models.normalize_assembly_cost(costs.get("assembly_cost")) or {}
    return {"amount": now.get("amount"), "currency": now.get("currency") or "", "note": now.get("note") or ""}


def assembly(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = AF._here(request, user, production, given, "assembly.cost")
    costs = _priced(production["die"], production["config"], False)
    was, note = _assembly_now(costs), AF._text(given, "note", 300)
    if "amount" not in given and note is None:
        raise Refused("nothing_said")
    amount, sign, off = was["amount"], "", given.get("amount", "").strip().lower() in AF.OFF
    if "amount" in given:
        amount, sign = (None, "") if off else _price(given["amount"], "amount", zero=True)
    if amount is None and not off:
        raise Refused("nothing_said")
    currency = _one_currency(given, [sign], models.CURRENCIES) or was["currency"] or costs_write.sheet_currency(costs)
    now = {"amount": amount, "currency": "" if amount is None else currency, "note": "" if amount is None else was["note"] if note is None else note}
    rows = [AF._row(None, k, a, b) for k, a, b in (("amount", _cost(was["amount"], was["currency"]), _cost(amount, currency)), ("note", was["note"], now["note"])) if a != b]
    return AF._card(user, production, sid, "assembly.cost", rows, {"new": now, "was": was})


def _save_assembly(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import routes as R
    AF._same(_assembly_now(_priced(die, config, False)), body["was"])
    _write(R.write_assembly_cost, user, die, config, body["new"], via)


# ── the prices of an order ───────────────────────────────────────────────────

def _the_order(request: Any, user: dict, production: Optional[dict], given: dict, entries: list) -> tuple[dict, AO._Bom, dict]:
    """The numbered order, else the one that has the named positions, else the person chooses."""
    where = [production] if production is not None else AO._productions(request, user, AF.RIGHTS["order.prices"])
    if not where:
        raise Refused("no_production")
    every = [(p, b, o) for p in where for b in [AO._Bom(p["die"], p["config"])] for o in b.orders]
    number = given.get("number", "")
    if AO._digits(number):
        every = [x for x in every if AO._numbered(x[2], number)]
        if not every:
            raise Refused("order_not_found", value=number[:40])
    open_ = [x for x in every if x[2]["status"] != "cancelled"]
    if not open_:
        raise Refused("order_cancelled", value=str(every[0][2].get("number") or "")) if every else Refused("no_orders")
    if not AO._digits(number):
        open_ = [x for x in open_ if all(AR._hits(x[1], x[2], _positions(x[2]), w) for w, _t in entries)] or open_
    if len(open_) > 1:
        raise Choose("order", [{**AO._at(p), "label": AR._order_label(p if production is None else None, o), "input": {**given, "number": str(o["number"])}} for p, _b, o in reversed(open_)])
    return open_[0]


def _positions(order: dict) -> dict:
    return {ln["part_id"]: ln.get("name") or {} for ln in order["lines"]}


def order_prices(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    if production is not None:
        AF._here(request, user, production, given, "order.prices")
    entries = _entries(given.get("prices"))
    if not entries or not all(tail for _w, tail in entries):
        raise Refused("nothing_said")
    read = [_price(tail, "price") for _w, tail in entries]
    said = _one_currency(given, [sign for _v, sign in read], models.CURRENCIES)
    production, bom, order = _the_order(request, user, production, given, entries)
    die, config, names = production["die"], production["config"], _positions(order)
    given = {**given, "number": str(order["number"])}
    stored = F.prices_of(die, config, order["id"])
    usual = [p.get("currency") for p in stored.values() if p.get("currency")]
    usual = max(set(usual), key=usual.count) if usual else costs_write.sheet_currency(_priced(die, config, bool(order.get("list"))))
    new: dict[str, dict] = {}
    for i, (word, _tail) in enumerate(entries):
        hits = AR._hits(bom, order, names, word)
        if len(hits) != 1:
            raise Choose("part" if hits else "not_found_position", [{**AO._at(production), "label": AF._two(names[p]), "input": _again(given, "prices", entries, i, BY_ID + p)} for p in hits or names],
                         word=AO._said(word))
        if hits[0] in new:
            raise Refused("price_twice", names=[AF._two(names[hits[0]])])
        new[hits[0]] = {"unit_price": read[i][0], "currency": said or (stored.get(hits[0]) or {}).get("currency") or usual}
    was = {pid: {"unit_price": (stored.get(pid) or {}).get("unit_price"), "currency": (stored.get(pid) or {}).get("currency") or ""} for pid in new}
    new = {pid: v for pid, v in new.items() if v != was[pid]}
    reason = AF._text(given, "reason", 300) or ""
    if new and order["status"] != "draft" and not reason:
        raise Refused("price_reason", value=str(order["number"]))
    rows = [AF._row(names[pid], "price", _cost(was[pid]["unit_price"], was[pid]["currency"]), _cost(v["unit_price"], v["currency"])) for pid, v in new.items()]
    if rows and reason:
        rows.append(AF._row(None, "reason", "", reason))
    card = AF._card(user, production, sid, "order.prices", rows, {"new": new, "was": {pid: was[pid] for pid in new}, "status": order["status"], "reason": reason}, item=order["id"])
    return {**card, "order": {k: order.get(k) for k in ("id", "number", "status")}}


def _save_order_prices(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import order_routes
    order, now = F._find(die, config, body["item"]), F.prices_of(die, config, body["item"])
    AF._same([order["status"], {pid: {"unit_price": (now.get(pid) or {}).get("unit_price"), "currency": (now.get(pid) or {}).get("currency") or ""} for pid in body["was"]}], [body["status"], body["was"]])
    _write(order_routes.write_prices, die, config, order["id"], user, {"lines": body["new"], "reason": body["reason"]}, via)


# ── a purchase made in a shop ────────────────────────────────────────────────

def _shop_state(given: dict) -> Optional[str]:
    state = AF._one_of(given, "state", SHOP_STATES)
    if state == "cancelled":
        raise Refused("shop_cancel")
    return state


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def _of_shop(order: dict, shop: str, number: str) -> bool:
    return (not shop or _plain(shop) == _plain(str(order.get("shop") or ""))) and (not number or _plain(number) == _plain(str(order.get("shop_order_number") or "")))


def _goods(bom: AO._Bom, given: dict) -> list[dict]:
    """The lines of the purchase: ``bearing=10@3.2; seal=5`` - ten at 3.2 each, and five without a price."""
    entries, out = _entries(given.get("goods")), []
    names = {pid: (*bom.name(pid).values(), pid) for pid in bom.parts if not bom.assembly(pid)}
    for i, (word, tail) in enumerate(entries):
        count, _at, cost = tail.partition("@")
        if "@" in word:
            word, _at, cost = (x.strip() for x in word.partition("@"))
        qty = AF._whole_number({"qty": count}, "qty", 1, O.MAX_QTY) if count.strip() else 1
        value, sign = _price(cost, "price") if cost.strip() else (None, "")
        hits = [] if word.startswith(AS_SAID) else AO._meant(word, names)
        if len(hits) > 1:
            tail = "%d%s" % (qty, "@" + cost.strip() if cost.strip() else "")
            entries[i] = (word, tail)
            options = [{"label": bom.name(p), "input": _again(given, "goods", entries, i, BY_ID + p)} for p in hits]
            raise Choose("part", [*options, {"label": {"en": "Not a part of the BOM", "zh": "不在 BOM 中"}, "input": _again(given, "goods", entries, i, AS_SAID + AO._said(word))}], word=AO._said(word))
        if hits:
            label = bom.name(hits[0])
        elif word.startswith(BY_ID) or not (said := AO._said(word.removeprefix(AS_SAID))):
            raise Refused("nothing_said")
        else:                                                         # "Lager|bearing": the English word of the marker, when the person's own is in another language
            other = word.partition("|")[2].partition("|")[0].strip()
            label = AF._two(other if other and assistant_words.foreign(said) and not assistant_words.foreign(other) else assistant_words.english("goods", said, fix=False))
        out.append({"name": label, "part_id": hits[0] if hits else "", "qty": qty, "price": value, "sign": sign})
    return out


def shop_record(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production = AF._here(request, user, production, given, "shop_order.record")
    die, config = production["die"], production["config"]
    shop, number, note = AF._text(given, "shop", 80), AF._text(given, "shop_number", 80) or "", AF._text(given, "note", 380) or ""
    if not shop:
        raise Refused("shop_missing")
    goods = _goods(AO._Bom(die, config), given)
    if not goods:
        raise Refused("goods_missing")
    there = [o for o in S.list_for(die, config) if number and o.get("status") != "cancelled" and _of_shop(o, shop, number)]
    if there:
        raise Refused("shop_order_exists", value=str(there[0].get("number") or number))
    fee, sign = _price(given["shipping"], "shipping", zero=True) if "shipping" in given else (0, "")
    currency = _one_currency(given, [sign, *(g["sign"] for g in goods)], S.CURRENCIES)
    if not currency and (fee or any(g["price"] is not None for g in goods)):
        raise Choose("currency", [{"label": AF._two(c), "input": {**given, "currency": c}} for c in S.CURRENCIES])
    currency = currency or costs_write.sheet_currency(_priced(die, config, False))
    came = AO._day(given.get("received", ""))
    state = _shop_state(given) or ("received" if came else "ordered")
    came = came or (assistant_day.today().isoformat() if state == "received" else "")
    ordered = AO._day(given.get("on", "")) or ("" if came else assistant_day.today().isoformat())
    if ordered and came and came < ordered:
        raise Refused("before_order", value=ordered)
    to_stock = given.get("stock", "").strip().lower() in AO.YES
    lines = [{"description": g["name"]["en"], "part_id": g["part_id"], "qty": g["qty"], "unit_price": g["price"] or 0,
              **({"allocations": [], "to_stock": g["qty"]} if to_stock else {})} for g in goods]
    rows = [AF._row(None, k, "", now) for k, now in (("shop", shop), ("shop_order_number", number), ("ordered_on", ordered), ("received_on", came), ("state", AF._pair(SHOP_STATES[state])),
                                                     ("place", {"en": "Stock", "zh": "库存"} if to_stock else ""), ("note", note)) if now]
    for g in goods:
        cost = {"en": "price not entered", "zh": "未填写价格"} if g["price"] is None else AF._two(_cost(g["price"], currency))
        rows.append(AF._row(g["name"], "goods", "", {"en": "%d × %s" % (g["qty"], cost["en"]) if g["price"] is not None else "%d, %s" % (g["qty"], cost["en"]),
                                                    "zh": "%d × %s" % (g["qty"], cost["zh"]) if g["price"] is not None else "%d，%s" % (g["qty"], cost["zh"])}))
    if fee:
        rows.append(AF._row(None, "shipping", "", _cost(fee, currency)))
    if len(rows) > AF.MAX_ROWS:
        raise Refused("too_many_rows", value=str(AF.MAX_ROWS))
    return AF._card(user, production, sid, "shop_order.record", rows, {"new": {"shop": shop, "shop_order_number": number, "ordered_on": ordered, "received_on": came, "currency": currency,
                                                                             "status": state, "notes": note, "lines": lines, "fees": [{"label": "Shipping", "amount": fee}] if fee else []}})


def _save_shop_order(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> str:
    from motor_ai_sim.production import shop_routes
    new = body["new"]
    if new["shop_order_number"] and any(o.get("status") != "cancelled" and _of_shop(o, new["shop"], new["shop_order_number"]) for o in S.list_for(die, config)):
        raise O.OrderError("fields_changed", "This purchase was recorded meanwhile. Nothing was written.", status=409)
    return _write(shop_routes.record, user, die, config, new, via)["id"]


SHOP_FIELDS = ("status", "received_on", "shop_order_number", "notes")


def shop_state(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    if production is not None:
        AF._here(request, user, production, given, "shop_order.state")
    state, came = _shop_state(given), AO._day(given.get("on", ""))
    new = {k: v for k, v in (("status", state or ("received" if came else None)), ("shop_order_number", AF._text(given, "shop_number", 80)), ("notes", AF._text(given, "note", 380))) if v is not None}
    if not new:
        raise Refused("nothing_said")
    where = [production] if production is not None else AO._productions(request, user, AF.RIGHTS["shop_order.state"])
    if not where:
        raise Refused("no_production")
    every = [(p, o) for p in where for o in S.list_for(p["die"], p["config"])]
    number, shop = given.get("number", "").strip(), given.get("shop", "").strip()
    found = [x for x in every if _of_shop(x[1], shop, "")] if shop else every
    if number:
        found = [x for x in found if _of_shop(x[1], "", number)] or [x for x in found if AO._digits(number) and AO._numbered(x[1], number)]
        if not found:
            raise Refused("order_not_found", value=number[:40])
    waiting = [x for x in found if x[1].get("status") not in SHOP_DONE] or [x for x in found if x[1].get("status") != "cancelled"]
    if not waiting:
        raise Refused("order_cancelled", value=str(found[0][1].get("number") or "")) if found else Refused("no_shop_orders")
    if len(waiting) > 1:
        raise Choose("shop_order", [{**AO._at(p), "label": _shop_label(p if production is None else None, o), "input": {**given, "number": str(o["number"])}} for p, o in reversed(waiting)])
    production, order = waiting[0]
    if new.get("status") in ("received", "partly_received"):
        new["received_on"] = came or order.get("received_on") or assistant_day.today().isoformat()
        if order.get("ordered_on") and new["received_on"] < str(order["ordered_on"]):
            raise Refused("before_order", value=str(order["ordered_on"]))
    was = {k: order.get(k) or "" for k in new}
    changed = {k: v for k, v in new.items() if v != was[k]}
    show = lambda k, v: AF._pair(SHOP_STATES[v]) if k == "status" and v in SHOP_STATES else v         # noqa: E731
    rows = [AF._row(_shop_label(None, order), {"status": "state", "notes": "note"}.get(k, k), show(k, was[k]), show(k, v)) for k, v in changed.items()]
    return AF._card(user, production, sid, "shop_order.state", rows, {"new": changed, "was": {k: was[k] for k in changed}}, item=order["id"])


def _shop_label(production: Optional[dict], order: dict) -> dict:
    """Our number, the shop and its number: no price."""
    text = " · ".join(str(x) for x in (order.get("number"), order.get("shop"), order.get("shop_order_number")) if x)
    return {k: text + (" · " + AO._title(production)[k] if production else "") for k in ("en", "zh")}


def _save_shop_state(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    from motor_ai_sim.production import shop_routes
    order = S.get(die, config, body["item"])
    AF._same(order and {k: order.get(k) or "" for k in body["was"]}, body["was"])
    _write(shop_routes.change, user, die, config, body["item"], body["new"], via)


# ── the stock ────────────────────────────────────────────────────────────────

def _may_correct(user: dict) -> bool:
    from fastapi import HTTPException
    from motor_ai_sim.production import stock_routes
    try:
        return bool(stock_routes.rights(user)[0])
    except HTTPException:
        return False


def _change(given: dict, was: int) -> Optional[int]:
    """How many the stock moves: ``count`` = what was counted, ``change`` = more or less by so many."""
    counted, more = AF._whole_number(given, "count", 0, O.MAX_QTY), AF._whole_number(given, "change", -O.MAX_QTY, O.MAX_QTY)
    if counted is not None and more is not None and counted - was != more:
        raise Refused("bad_number", field="count", value=given["count"].strip()[:40])
    return counted - was if counted is not None else more


def stock_correct(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """The stock is one for all productions: the open production, else the first one with the right, only keeps the card."""
    where = [production] if production is not None else AO._productions(request, user, AF.RIGHTS["stock.correct"])
    if not where or not AF.RIGHTS["stock.correct"](user, where[0]) or not _may_correct(user):
        raise Refused("no_right")
    items, word = {it["key"]: it for it in ST.items()}, given.get("item", "").strip()
    if not items:
        raise Refused("empty_stock")
    label = lambda it: AF._two(" · ".join(dict.fromkeys(x for x in (it["description"], it["code"] or it["mpn"]) if x)) or it["key"])         # noqa: E731
    hits = AO._meant(word, {k: (it["description"], it["code"], it["mpn"], k) for k, it in items.items()}) if word else []
    if len(hits) != 1:
        raise Choose("stock_item" if hits or not word else "not_found_stock_item", [{"label": label(items[k]), "input": {**given, "item": BY_ID + k}} for k in hits or items], word=AO._said(word))
    it, location, reason = items[hits[0]], AF._text(given, "location", 200), AF._text(given, "reason", 300) or ""
    moved = _change(given, it["qty"])
    if moved is None and location is None:
        raise Refused("nothing_said")
    if moved and it["qty"] + moved < 0:
        raise Refused("stock_below_zero", names=[label(it)], value=str(it["qty"]))
    if moved and not reason:
        raise Refused("stock_reason", names=[label(it)])
    rows = [AF._row(label(it), "count", str(it["qty"]), str(it["qty"] + moved))] if moved else []
    if location is not None and location != it["location"]:
        rows.append(AF._row(label(it), "location", it["location"], location))
    if rows and moved:
        rows.append(AF._row(label(it), "reason", "", reason))
    body = {"new": {"item": it["key"], "qty_delta": moved or 0, "reason": reason if moved else "", **({"location": location} if location is not None else {})}, "was": [it["qty"], it["location"]]}
    return {**AF._card(user, where[0], sid, "stock.correct", rows, body), "title": {"en": "Stock", "zh": "库存"}}


def _save_stock(user: dict, production: dict, die: str, config: str, body: dict, via: str) -> None:
    if not _may_correct(user):
        raise O.OrderError("field_right_required", "Your account cannot change this.", status=403)
    it = next((x for x in ST.items() if x["key"] == body["new"]["item"]), None)
    AF._same(it and [it["qty"], it["location"]], body["was"])
    _write(ST.correct, AF._email(user), body["new"], via)


# ── the tables of ``assistant_fields`` ───────────────────────────────────────

ANSWERS: dict[str, Callable] = {"part.add": add, "part.price": price, "assembly.cost": assembly, "order.prices": order_prices, "shop_order.record": shop_record, "shop_order.state": shop_state,
                                "stock.correct": stock_correct}
AF.TAB.update({"part.add": "bom", "part.price": "bom", "assembly.cost": "bom", "order.prices": "orders", "shop_order.record": "orders", "shop_order.state": "orders", "stock.correct": "stock"})
AF.RIGHTS.update({"part.add": AF._editor, "part.price": access.can_edit_costs, "assembly.cost": access.can_edit_costs, "order.prices": access.can_order_and_price,
                  "shop_order.record": access.can_order_and_price, "shop_order.state": access.can_order_and_price, "stock.correct": access.can_order_and_price})
AF.SAVES.update({"part.add": _save_new, "part.price": _save_price, "assembly.cost": _save_assembly, "order.prices": _save_order_prices, "shop_order.record": _save_shop_order,
                 "shop_order.state": _save_shop_state, "stock.correct": _save_stock})
