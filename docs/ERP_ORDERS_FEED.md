# Placed orders for the ERP

AeroStator makes the orders for motors and motor parts, from the parts list of a production; the ERP makes all the others. The ERP reads the
orders of AeroStator here and takes each of them over once, under the id AeroStator gave it. Nothing can be written through this route.

## `GET /api/erp-export/orders`

The same access as `/api/erp-export/directory` and `/api/erp-export/motor-prices`: `Authorization: Bearer <ERP_SYNC_TOKEN>`, or the session of an
administrator who wants to see what the ERP receives.

| parameter | |
|---|---|
| `changed_since` | optional; a time with its zone (`2026-12-25T10:00:00Z`, `2026-12-25T12:00:00%2B02:00`). Only the orders that changed at that time or later. Without it: all of them |

    {"schema": "aerostator-erp-export-1", "generated_at": "2026-12-25T10:00:00Z", "as_of": "2026-12-25T10:00:00Z", "orders": [
      {"id": "ord_0123456789ab", "number": "PO-2026-0042",
       "production": {"id": "DIE/CONFIG", "die": "DIE", "config": "CONFIG"},
       "status": "ordered", "supplier_company_id": "co_0123456789ab",
       "first_placed_at": "2026-12-24T09:30:00Z",
       "status_dates": [{"status": "ordered", "at": "2026-12-24T09:30:00Z", "on": "2026-12-23"}],
       "placed_by": "us", "list": "parts", "revision": "1.2", "motors": 10, "seller_order_no": "W2026-1", "seller_order_date": "2026-12-24", "currency": "EUR",
       "lines": [{"part_id": "pt_shaft", "name": {"en": "Rotor shaft", "zh": "转子轴"}, "category": "cnc", "revision": "B",
                  "qty": 11, "qty_received": 4, "unit_price": 12.5, "currency": "EUR"}],
       "changed_at": "2026-12-25T09:59:00Z"}]}

**How to read it.** Keep `as_of` of the answer and send it as `changed_since` next time, unchanged; do not use the clock of the ERP. An order that
changed in that very second is given twice, so write by `id`: the same order again replaces the one that is there. When in doubt, read without
`changed_since`: the answer is always the whole state.

| field | |
|---|---|
| `id` | the key: unique over all productions, never used again, stays when the motor is renamed |
| `number` | the order number people see and the supplier has. It can change once while the order is not placed; keep it as text beside the key |
| `production` | the motor; `id` is the one of `/motor-prices`. It changes when the motor is renamed |
| `supplier_company_id` | the `id` of the company in `/directory`; `null` when none is recorded |
| `first_placed_at` | when the order was placed for the first time |
| `status_dates` | every change of the status, the oldest first. `at` is the time of the entry, `on` the day a person typed for it (ordered, paid), or `null` |
| `placed_by` | whose order it is: `us` (placed by one of our people or by an agent account), `factory` (placed by a producer, who buys for the motors it makes for us), or `null` when that cannot be said, for example because the account does not exist any more. Never a name or an address |
| `list` | `parts`, or `tooling` for tools and fixtures |
| `revision` | the revision of the production that was released when the order was placed; `null` when none was |
| `motors` | for how many motors the parts are; `null` for tooling |
| `seller_order_no`, `seller_order_date` | the number the seller (a shop) gave this order on its own site, as a person typed it, and the day; both `null` while none is written. They can be written, changed and taken off at any time after the order was placed |
| `qty`, `qty_received` | pieces ordered, and pieces of this order received so far |
| `unit_price`, `currency` | the price of one piece, `null` while no price is set |
| `currency` of the order | the one currency of its lines; `null` without prices or with different currencies |
| `changed_at` | the time from which this feed gives the row as it is now |

`placed_by` is decided once, when the order is placed, and kept with the order: a role that changes later does not change it. The role of the account goes
before the role in the production, because our own people are members of productions too. An order that was taken back and placed again belongs to whoever
placed it last. The orders placed before the field existed got it once, from the roles at that time.

## Status

| status | |
|---|---|
| `ordered` | placed with the supplier |
| `paid` | placed and marked as paid |
| `cancelled` | cancelled after it was placed |
| `withdrawn` | was placed and then taken back: it is a draft again, or it was deleted. The row has no `placed_by`, `list`, `revision`, `motors`, `seller_order_no`, `seller_order_date`, `currency` and `lines`: what is in a draft is not told |

An order that was never placed is not in the feed. An order that was taken back can be placed again: the same `id` comes with `ordered` and the lines
it has now, and `status_dates` shows both. A cancelled or withdrawn order stays in the feed.

An order whose production cannot be found at the moment (its folder is moved while the motor is renamed) is left out of the answer, and becomes
`withdrawn` only when it is still missing an hour later. So **an order that is missing from an answer has not been withdrawn**; only a row with the
status says so.

## Not in the feed

Bank details, payment references and proofs, names and addresses of persons, internal notes and notes to the supplier, reasons of a cancellation,
files, names of customers and projects, and the orders of the web shop.

The purchases of parts in a shop that are recorded afterwards, from the order of the shop ("Shop orders"), are not in the
feed either, by design: they are records of their own beside the orders, although their numbers come from the same row (`PO-2026-…`). They are always our own purchases.

## Errors

| status | |
|---|---|
| 401 | no token, or a wrong one |
| 403 | signed in, but not an administrator |
| 422 | `changed_since` cannot be read or has no time zone |
| 503 | a file of a production cannot be read now. Nothing is given, because a part of the orders would look like all of them; ask again later |

## Inside

`changed_at` is not stamped where an order is written: `erp_export.orders_export` compares each row with the one it gave last and keeps a digest, the
time and the last known head of the order (no prices) in `erp_orders_feed.json` in the production root, beside `order_numbers.json`. So no way of
changing an order can be forgotten. When that file is lost, the next answer gives every order once more as changed; the same happens once after a
release that adds a field to the row.
