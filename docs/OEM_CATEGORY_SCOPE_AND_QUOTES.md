# A factory member limited to part categories, with his own quotes (design note, 2026-12-15)

Task: `TASK_oem_category_scope_and_quotes` (owner 2026-12-15, through the coordinator). First use: a CNC supplier who sees all CNC parts
of the productions he is a member of, downloads their files himself and enters his own prices. Status: **design, waiting for answers to
the open questions below; nothing is built yet.**

## Open questions (answer before the build)

Each has a recommendation; "yes" to all of them is a complete answer.

1. **Which category counts.** A part's category is stored only when an editor chose or accepted it (`parts.json` `category`). Otherwise the
   screen shows a *proposal* from the name and material. **Recommendation: the stored category only.** A part without one is hidden from a
   scoped member. Editors confirm "CNC" on the parts first: the BOM already has the category column, and this PR adds a one-click
   "accept all proposals of category X".
2. **Files that belong to no part:** general documents, certificates, the process document and PDF, step photos, attachments of the
   General thread, the assembly STEP, the motor specification and the motor test sheet. **Recommendation: hidden from a scoped member by
   default.** An editor can mark a single document "also for categories …". The motor specification and the test sheet stay hidden.
3. **Discussion threads.** **Recommendation:** he sees the threads of his parts only and may open one on his part. The General thread
   and other parts' threads return 404. Mentions and unread counts follow the same rule.
4. **Revisions.** **Recommendation:** he sees a revision only when it touches one of his parts, and only those lines and files. He has to
   acknowledge only those revisions. The revision e-mail to him lists only his parts.
5. **Write paths an oem member has today**: checklist status, procurement row edits, schedule actuals, proposals, document upload, thread
   messages. **Recommendation:**
   - proposals, document upload and thread messages are allowed on his parts only;
   - checklist items are allowed only for his parts' items;
   - procurement row edits and schedule actuals are not allowed, because they are ours and production-wide.
6. **The whole-motor model outside Production** (`/api/model3d/...`: whole motor STEP, GLB and BOM). It is gated by catalog motor access,
   not by production membership. **Recommendation:** the account gets no catalog motor grant (the coordinator's step when the account is
   made). The code also refuses those routes to an account whose only access comes from a scoped membership.
7. **Whose quote it is.** **Recommendation:** per supplier company when the member has a confirmed Directory affiliation, otherwise per
   e-mail address. Two people of the same supplier then see and edit the same quotes; two suppliers never see each other's.
8. **Who sees all quotes side by side.** The owner and admins (full money view), and the holder of `orders_prices`. **Question:** do
   engineers without the right also get read-only access? Today they read the purchase side. **Recommendation: yes, read-only.**
9. **"Copy into the Cost estimate".** **Recommendation:** copy into the production's cost row of that part:
   - the unit price at the chosen quantity break, converted to the cost list currency with the dated rate already used by the cost
     estimate;
   - `price_source` = the quote id, so the source is kept.
   Copying into an order line is a later step, unless you want it in this PR.
10. **E-mails and digests.** The digest builds one shared text for all recipients. **Recommendation:** in this PR a scoped member gets no
    digest. He gets only the revision e-mails filtered to his parts. A per-recipient digest is a follow-up.
11. **NDA.** Unchanged gate: no file before the user's NDA step. **Recommendation:** the "My parts" page shows which NDA applies (the
    account's platform NDA: signed or not, and the date). It does not offer a separate supplier NDA in this PR.

## Today (checked on base 90b3f55c)

- **Roles.** Production members are owner, engineer or oem (`production.json` `members[]`: email, role, rights).
- **What an oem member reads.** Behind the NDA gate he reads every part, BOM row, procurement row, drawing, STEP, DXF, process, checklist,
  thread, proposal and revision. He also reads the documents zip and the factory BOM Excel.
- **What he does not read:**
  - internal documents;
  - orders, unless he holds `orders_prices`;
  - costs, unless `share_costs_with_oem` is on, and then cost rows without commercial fields.
- **What he writes:** the checklist, procurement rows (any part id), schedule actuals, proposals, uploads and thread messages.
- **`orders_prices`.** It is the purchase view of the whole production (all cost rows, order prices, price sources), plus creating, placing
  and paying orders. It never includes margin or selling price.
- **Part identity.** One part id (`parts.json` `id`). Every row is keyed by it: BOM, procurement, costs, threads, proposals, order lines,
  checklist `part:<id>` and revision lines.
- **Files** hang on a part (`drawing_files`, `optional_step`) or on a `documents.json` row (`part_id` optional). Some files have no part.
- **`COMMERCIAL_COST_FIELDS` strips the keys** `quote`, `quotes`, `quote_id`, `quote_total` and `quoted_price` from non-full money views.
  Supplier quotes therefore get their own names: `offers`, in their own store and routes.

## Design

### 1. The scope: one rule in `production/access.py`

- **Member field.** A member row may carry `categories: ["cnc", ...]`, only for role `oem`. Absent means the whole production, exactly as
  today. `models._member_row` / `normalize_members` keep the field. The admin member routes carry it the way they carry `rights`.
 
- **Rule functions:**
  - `access.part_scope(user, production) -> None | frozenset[str]` (None = unscoped; admins, owners and engineers always None);
  - `access.visible_part_ids(user, production, parts) -> None | set` (stored category in scope);
  - `access.file_scope(user, die, config)`: the file ids reachable from his parts. Sources: the part links, the `documents.json` rows of
    those parts, the attachments of his parts' threads, his parts' revision files, and documents marked for his categories.
- **Out-of-scope requests** for a part, file, row or thread get 404. A production-wide route a scoped member does not get at all also
  answers 404, never 403, so nothing reveals what exists. The list is in the table below.

| Group | Routes | Scoped member |
|---|---|---|
| Part lists | parts, assembly (tree reduced to his parts, no cost roll-up), bom (his rows), procurement (his rows: qty, material, finish, notes; no supplier / price fields), part_files, documents, checklist (his part items), die timeline, the production list | filtered |
| Files | `files/{file_id}`, `model.glb` | only `file_scope`, else 404 |
| Bundles | `documents.zip`; factory `bom.xlsx` and checklist Excel | built from his parts only |
| Process | process, process_document (PDF), assembly_process | 404 (question 2) |
| Money and orders | costs, orders, invoices, categories, price suggestions | 404 |
| Threads, proposals, revisions | as questions 3 and 4 | filtered |
| Writes | as question 5; a part id outside his scope | 404 |
| Production level | schedule, motor spec, motor view, test sheet, spec_config, lifecycle | 404 |
| Outside Production | messages unread counts, motor-tests documents list, project productions panel, model3d | filtered / 404 (question 6) |

- **Category changes take effect at once.** Nothing is cached per member: every request reads `parts.json`.
- **Unscoped members get byte-identical answers.** Every filter is a no-op when `part_scope` is None. The tests compare full responses
  before and after for owner, engineer, unscoped oem and admin.

### 2. Supplier quotes ("offers")

- **Store.** `offers.json` of the production: `{offers: [{id, part_id, supplier_key, breaks: [{qty, unit_price}], currency, lead_time_days,
  moq, tooling_nre, valid_until, note, file_id?, created_*, updated_*}], log: [...]}`.
  - `supplier_key` = `company:<id>` or `email:<address>` (question 7).
  - Currencies: EUR, USD, CNY (the ones the cost estimate converts).
- **His routes.** `GET/PUT/DELETE /api/production/{die}/{config}/offers/mine[/{part_id}]` and an upload of his quotation file. Only parts in
  his scope, only his `supplier_key`. Validation: quantity breaks ascending, prices > 0, `valid_until` a date.
- **Our view.** `GET /api/production/{die}/{config}/offers`, for the owner, admins and the `orders_prices` holder (and engineers read-only,
  question 8): all quotes per part side by side, with expiry flags.
  - `POST .../offers/{id}/copy-to-costs` with `{qty}` writes the cost row through the existing cost write path (`costs_write`), with
    `price_source = "offer:<id>"`.
- **Log.** Every change is a log row: who, when, old -> new. Our view shows it.
- **Payload hygiene.** Every payload a scoped member gets is built from a whitelist. A test walks every JSON he receives and asserts no
  key from `COMMERCIAL_COST_FIELDS`, no `unit_price` / `cost` / `margin` / `selling` / `price_source`, and no other supplier's
  `supplier_key`.

### 3. Admin screen

- **"Parts he sees"** in the production's Members (admin drawer and the owner's card): all / categories (multi-select from
  `categories.CATEGORIES`).
- **Preview.** The number of parts and their names he would see. Switching shows what he gains and loses as a diff list before saving.
- **Changes are audited.** Customers of projects still never see productions (#1165).

### 4. "My parts" page

- **Where.** A new top-level page for an oem account.
- **What it shows:**
  - all productions where he is a member;
  - per production, his parts: name, drawing number / revision, quantity per motor x order quantity, material, finish, files, and his
    quote state (not quoted / quoted / expired);
  - "Download all", per production and across all;
  - the NDA state (question 11).
- **Languages.** EN + full zh-CN; the supplier reads Chinese. The production module's existing bilingual fields are used as they are.

### 5. Tests (as the task lists them)

- **Route sweep:** a scoped member gets 404 on every production route outside his scope. Covered: part, file, BOM row, order, cost,
  checklist, test sheet, export, zip and thread.
- **Category moves:** a part moved into or out of CNC appears or disappears at once; a part without a category is hidden.
- **Quotes:**
  - two suppliers on one part see only their own quotes;
  - no commercial key in anything a scoped member receives;
  - the owner view lists all;
  - copy to costs keeps `price_source`.
- **Regression:** unscoped members (owner, engineer, oem, admin) get byte-identical answers on every route of the sweep.

### Not in this PR

- No account, no membership and no deploy: the coordinator does those with the owner's yes.
- No per-recipient digest (question 10).
- No order-line copy (question 9).

## His orders and a price on every line (2026-12-16)

The owner asked that a category-scoped supplier sees the orders placed with his company, with an order lit up while it still has lines
without his price, and that he can price every line of it.

- **Supplier company.** A factory member row may carry `company_id`, a company of the Directory, set by an admin in Production access
  ("Supplier company") and audited (old -> new). An unknown id or a company on a non-factory row is refused. A bulk member write that does
  not mention it keeps it. When the field is empty, his confirmed Directory affiliation is used if he has exactly one: the same link
  `offers.supplier_key` already groups his quotes by.
- **His orders.** `GET …/offers/orders` (in `SCOPED_ROUTES`) lists the orders of this production whose supplier is his company and whose
  status is ordered or paid. Drafts, cancelled orders and other suppliers' orders are not listed. Every line is listed, also a part outside
  his categories, as an explicit projection: position, name, material, finish, coating, revision, quantity and his quote state. No price of
  ours, no internal note, no file hash, no other member. `unpriced` counts the lines without a valid quote (none, or expired).
- **Quoting every line.** The `offers/mine` routes accept a part of his categories or a line of one of his own placed orders. For a part
  outside his categories that opens only the quote: its files, threads, BOM row and part record stay hidden. When the order is cancelled
  the part is closed again; his quote stays for our side to read.
- **Where he sees it.** The Quotes tab shows "My orders" above "My quotes", the orders still waiting for prices first and highlighted,
  with "Enter price" on each line. My parts shows "N order lines wait for your price" per production, and the chip opens that production
  on its Quotes tab.
- **Not in this change.** Reading prices from an uploaded quotation file; the e-mail and Order thread when an order is placed.

## Placing an order tells the supplier (2026-12-16)

The owner asked that placing an order sends the supplier an e-mail and a message in the project, in the same click, after he has seen
both texts (answers Q1-Q3 of the same day: one click; an "Order N" thread in the production Discussion; the supplier company on the
member row).

- **One window, one click.** "Ordered" (Orders tab and the Make order panel) opens the place window. It shows the order date, the mail
  exactly as Send would send it (To, CC, subject and body editable, the files, no prices) and the message of the order thread (EN + ZH,
  every line, no price), with the supplier's members who will read it. One button places the order, posts the message and sends the
  mail. With no address, or "Send this e-mail" off, it places and posts only. `GET …/orders/{id}/place/preview`, then
  `POST …/orders/{id}/place` (`production/order_place.py`).
- **Safety.** `POST …/ordered` alone stays silent. The place step needs the `digest` of the preview it confirms and is refused when the
  order changed since (409 `stale_preview`). It is refused for an agent account (403). A mail that cannot go is refused before anything
  changes. A mail that fails at the mail server leaves the order placed and the message posted, and the window says so.
- **The order thread.** `threads.json` rows with `order_id`, `order_number` and `supplier_company`. They are read by who reads the orders
  (editors, admins, the orders right) and by the members of that supplier company (`scope.order_thread_visible`, `Scope.his_thread`).
  Another factory member, another supplier and a project viewer do not see them. An order thread is never the General thread and is
  never opened to the customer. An attachment in it is the supplier's file in the file rule (`_order:<company>`). Its unread messages
  count only for who may read it. Its digest lines need the internal capability (our side).
- **An assembly line.** An assembly ordered from the supplier is quotable by him like any other line of his order (it was counted as
  unpriced but had no Enter price), and our quote view lists an assembly once a supplier has quoted it.

## The supplier submits his prices for an order (2026-12-16)

Owner, final answer of the same day (it replaced "at once" and "a mail per change"): «изменения вступают в силу когда ордер resubmit и тогда
письмо», and the supplier presses it. An empty line takes his price at any status (Q1); a quote given before the part changed is marked and
its price applies (Q4). Code: `production/order_quotes.py`.

- **His quotes are a draft.** Saving or changing a quote writes nothing into an order and sends nothing. On each of his orders (Quotes tab,
  My orders) he sees, per line, his price now (break for the line's total quantity, his currency), or why there is none (no quote, expired,
  below the first break), what he submitted last, and "not submitted" where they differ. The order counts "N prices not submitted".
- **Submit prices / Submit again** (`POST …/offers/orders/{order_id}/submit`, in `SCOPED_ROUTES`; only an ordered or paid order of his
  company). He is shown what goes in and what has no price, then his current price of every line goes into that ONE order:
  - a history row (old with its source -> new) and an `order_price` audit row per change, plus a `supplier_prices` submit audit row;
  - "was X (source)" kept where a typed, invoice or earlier price was replaced, until a holder of the price right dismisses it;
  - ONE mail to our side, sent in the same step, listing every line old -> new, the lines that kept our price, and the lines without a
    price. Recipients: the global non-agent admins, the production's owners and the other non-factory holders of the price right; never a
    factory member, never an agent. A refused mail does not undo the submit: the order shows "Supplier prices submitted … - the e-mail did
    not go out".
- **Re-submit rule.** A line whose price we typed (or took from an invoice) at or after his last submit keeps ours, unless his quote for
  that part changed since that submit. "Changed" is compared by the quote's values (breaks, currency, lead time, MOQ, tooling, validity,
  note), never by its time alone.
- **Our side.** Only submitted prices are in the order; his draft edits never are. An order event of ours (created, edited) pulls no quote.
  A quantity edit that moves a submitted line to another break of the submitted quote is shown as "Quantity changed: waiting for his
  submit"; the price stays. `costs.json` is never written here: that stays "Apply prices to the BOM".
- **Stored.** `order_prices.json` (`source: "quote"`, `offer_id`, `qty_break`, `quoted_at`, the submitted `breaks`); `quote_submits.json`
  per order (when, who, every submitted line with the quote's fingerprint, the number of changes, the mail result).
- **Part changed after the quote.** A document of the part uploaded, a revision line naming it, or an edit of its name or drawing fields
  after the quote date marks the order line and our quote view. The price still applies.
- **Orders list.** The order's total per currency and the count of priced lines, for who sees order prices (`can_see_order_prices`, the
  rule of the order detail). The list says "3 of 5 priced" when lines are missing.

## His quotation file for an order (2026-12-16)

Owner: «…или импортировал файл и агент их забивал сам»; the prices still take effect only through his submit. Code:
`production/quote_import.py`.

- **Upload.** On each of his orders, "Import quotation file": one PDF, picture or xlsx (`POST …/offers/orders/{order_id}/quotation`, in
  `SCOPED_ROUTES`; only a placed order of his company). The file joins the production's quotation files (`offers.quotation_file_ids`):
  404 on every production file path, served by the offers routes to him and to who sees order prices
  (`GET …/orders/{order_id}/quotations`).
- **Reading.** The site agent proposes: the reader of `invoice.py` (the server's Haiku key, the same file handling and limits, the same
  strict JSON parse) with a quotation prompt. It matches the file's lines to THAT order's lines only; the model never sees a price of ours.
  Each proposed line passes `offers.clean`. A line matched by name only is flagged `review`, a part found twice `ambiguous`, a line
  without readable values `unreadable`. Lines of the file that are not in the order are listed as unmatched.
- **Nothing saved before his click.** He checks each line against his current price, corrects a price, unticks a line. "Save to my prices"
  writes the ticked lines into his quotes, a draft with nothing in the order. "Save and submit" then runs the order's submit (one mail
  to our side).
- **Cap.** The reads spend the server's key on a supplier's click: at most 5 per order and 20 per production per rolling day; a failed
  read counts.

## Our side uploads a supplier's quotation file (2026-12-16)

Owner: «и мы и поставщик может загружать цены». Who confirms after OUR upload is still open; `quote_import.OUR_UPLOAD_NEXT` holds the answer.

- **Upload.** On a placed order (ordered or paid, with a supplier), "Upload the supplier's file" (`POST …/orders/{order_id}/quotations`).
  Allowed for a holder of the price right who is no factory member and no agent account. The same reader, limits and caps as the
  supplier's own upload; the reads count with his company's. The proposal is stored against the order with `uploaded_by`.
- **Our side's list** (`GET …/orders/{order_id}/quotations`) shows every file read for the order: his and ours, who uploaded it, the read
  prices and flags, the file, and the next step after our upload.
- **The next step, behind the switch `OUR_UPLOAD_NEXT`:**
  - `None` (until the owner answers): kept for our side only. The supplier sees nothing, and confirm answers 409 `waiting_for_decision`.
  - `"supplier"`: the proposal appears on his order (marked as uploaded by us, without our address) for his check, save and submit, the
    same steps as his own upload.
  - `"ours"`: our person ticks lines and enters them into the order (`POST …/quotations/{import_id}/confirm`): source `supplier_file`, a
    history row "entered by us from the supplier's file", "was X (source)" where a price was replaced, and one mail to our side. His own
    quotes are not touched.
