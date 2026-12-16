# Production: orders

You work in the BOM of a production. Orders are made from it.

**Making an order.** In the BOM pick parts by category (or tick single parts), choose a quantity and press **Order this part** / **Make order**. The manufacturer can stay empty: **Not chosen yet – save as draft** keeps a draft without one. The manufacturer comes from the Directory list; **+ Add manufacturer** adds a new company for the administrators to review. You get an **Excel list** and a **ZIP of drawings and models**; nothing is sent to the manufacturer from the app and no price is ever in these files.

**Laser nesting.** Only copper plates and FR4 insulation are nested for laser cutting, one sheet per material and thickness (sheet width 500 mm, gap 1 mm by default; **Sheet width, mm**, **Gap, mm**, **Allow mirroring**). Stator and rotor lamination plates are not laser-cut and are not nested. A part with no thickness or no single DXF holds its group back; the nesting is made in the background and **Make nesting again** repeats it.

**Positions.** While the order is a draft, **Add position** adds parts and **Remove** takes one out (the last one cannot be removed: delete the draft). Quantities can be edited; press **Save changes** (or **Save positions**) before anything else. A placed order cannot change its positions: **Revert to draft** first.

**Life of an order.** Draft → **Mark as ordered** (writes the manufacturer, date, quantity and the order number into the ordering status of the parts) → **Mark as paid** (a status mark only: nothing is paid in the app, no bank data is kept). **Revert to draft** is for an order marked as ordered by mistake (not paid, nothing received). **Cancel order** needs a reason and keeps the order in the list as cancelled; **Delete draft** removes only a draft (its PO draft is cancelled, the number is not reused). **Receive** records the goods receipt (accepted / rejected quantities). Each order has a number; the draft purchase order (PO) sits in the Directory, which only administrators read, so note the number.

<!-- prices -->
**BOM prices.** On the motor BOM, **Price / motor** (`unit_price` in the API) is the price of the line for ONE motor: the piece price × the quantity per motor, never the price of one piece. To enter a supplier's piece price through the API, send `piece_price` instead; the app multiplies it by the quantity per motor (a row whose `unit_price` and `piece_price` disagree is refused). On the tooling list the price is per piece. When the quantity per motor of a priced part changes, the piece price is kept and the price per motor follows; the page says which lines changed.

**Prices.** Prices of an order are visible only to those who may see order prices, and are never in the Excel or the ZIP. **Price history** shows how the price of a part changed and why. **Apply prices to the BOM** (**Apply**) copies the order's piece price into the BOM: the motor BOM stores the piece price × the quantity per motor. Parts that are not in the BOM or have no quantity per motor are skipped and named. **Assembly cost** is one value per motor for the whole production: enter it in the cost summary under the BOM, in the line **Assembly cost** (amount, currency, note). It is added to the cost per motor and multiplied by the order quantity. The owner, administrators and the named member of the manufacturer with the orders right can change it; anyone else who sees prices can only read it. It is also in the BOM Excel export.
<!-- /prices -->

<!-- edit -->
**Prices from an invoice.** **Fill from invoice** / **Upload invoice (PDF, xlsx, photo)** reads a factory invoice with the server agent and proposes prices and lead times; nothing changes until **Confirm selected** or **Confirm all**. Lines matched by name are marked **Matched by name: check**; lines not matched to the list are never applied.
<!-- /edit -->

**Who can do what.** The owner of the production and administrators can do everything. A named member of the manufacturer (OEM) who was given the orders right can also create, change, place, pay, cancel and delete orders and sees and edits the purchase prices. An engineer can only look: orders, drawings and goods receipts, and the purchase prices, but cannot change them. The OEM's margin is never shown to the manufacturer. If the person asking cannot do something, say who can; never promise an action the rights block below does not allow.
