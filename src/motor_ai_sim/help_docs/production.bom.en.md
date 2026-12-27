# Production: BOM

<!-- scope:parts -->
Open **BOM** to review the parts available to your account. A row opens its part card below the table with the part details, current drawings and model, linked documents and discussion. A factory account has its own list: **PDF** and **STEP** open from the row, the category buttons and **Find a part** filter it, and the part opens beside the list, on a phone over the page. The columns visible to you mean:

- **#**: row number.
- **Title**: part name; select it to open the part card.
- **Type**: **Made**, **Purchased**, **Consumable**, or **Sub-assembly**, as assigned to the part.
- **Per motor**: quantity used in one motor.
- **Order qty**: pieces required for this production batch.
- **Procurement**: current procurement state.
- **Ordered**: recorded order date.
- **Due**: need-by date; if unset, the recorded due date.
- **Received**: date when accepted receipts meet the required quantity; hover for receipt quantities. It stays blank while receipts are partial.
- **Material / finish**: the part's material and finish.
- **Coating**: coating value/category where available.

<!-- own_quotes -->
In **Quotes**, enter or update your own offer for assigned parts. Enter unit prices by quantity break, currency, lead time, minimum order quantity, tooling charge, validity date and note, then select **Save**; an offer file can be attached. In **My orders**, use **Enter price** or **Edit**. **Import quotation file** extracts a file for review and saves nothing until you confirm it. Use **Submit prices** to send entered prices for that order; after a change, use **Submit again**. Your quote is private to you and MOTRES.
<!-- /own_quotes -->
<!-- /scope:parts -->

<!-- scope:full -->
The production **BOM** also shows quantities, materials and procurement progress. The **Order qty** control above the table is the number of motors in the production order. The table's **Order qty** is the number of pieces required for the batch: for ordinary rows it is **Per motor** multiplied by **Order qty**; a **per order** row has one fixed batch quantity. Changing **Order qty** recalculates ordinary row totals, but leaves per-order quantities and the Tooling list unchanged.

Select **Show in 3D** on a part to open it in the **3D** tab.

The procurement columns are:

- **Procurement**: **Received** means accepted receipts meet the required quantity; **Partial** means some was accepted but the requirement is not met; **Late** means expected arrival is before today; **At risk** means expected arrival is later than the need-by date; **Confirmed** means a supplier date is recorded; **Ordered** means an order date is recorded; **To order** means the order-by date has arrived but the part is not ordered; **Not ordered** means the remaining need is not yet due to order. A purchase recorded as a shop order counts for the parts named on its lines: **Partly ordered** means fewer pieces are bought than needed; the count under the state is ordered / needed, and pointing at the state lists the purchases. A cancelled shop order counts for nothing.
- **Ordered**: date recorded for the order.
- **Due**: need-by date; if unset, the recorded due date.
- **Received**: date when accepted receipts cumulatively meet the required quantity; hover the date to see receipt quantity details. It may remain blank while receipts are partial.

Use the **Tooling** tab for tooling and fixtures. Its quantities are total quantities, independent of **Order qty**.

<!-- order_reader -->
**Ask the assistant what is missing.** In this chat ask "what is not ordered yet?", "what is still to order of the magnets?" or "which parts have no drawing or no supplier?". The answer lists the parts of the BOM and of the Tooling list, grouped by reason, for example **In no order** or **No drawing**. Who may order also sees **Prepare a draft order** below the list.

**Ask the assistant what is still to come.** "What is ordered and not received?" lists the open positions per order and per shop order, with the quantity received and the expected date; a date that has passed is marked late. "What is missing for the assembly?" compares the need of the BOM with what was received and what is on its way, for the motors of the production or for the number you name ("for 2 motors"). Pieces in stock are shown, not subtracted. "Which parts have no price?" is answered to people who see the purchase prices.
<!-- /order_reader -->

**Ask the assistant to fill in the purchasing of a part.** "The lead time of the shaft is 21 days", "the supplier promised the magnets for 15 March", "we need the covers by 1 April". It fills in supplier, lead time, requested date, promised date, need-by date and the note of the part; several parts can be named at once. The card shows each field as it is now and as it will be, and **Save** writes it. If somebody changed one of these fields in the meantime, nothing is written: ask the assistant again. Order numbers, order dates and received quantities come from the orders.

<!-- editor -->
**Ask the assistant to fill in a part of the BOM.** "The material of the shaft is 42CrMo4", "two bolts per motor", "coating of the cover: black anodised", "we build 12 motors". It fills in name, material, specification, coating, thickness, category, the quantity per motor and the number of motors of the production. Drawings and deleting stay on the page.

**Ask the assistant to add a part.** "Add a washer M4, material A2, eight per motor" or "add an assembly fixture to the tooling". A part with the same name is not added a second time. The card shows the fields; **Save** adds the part and its line in the list. When you do not say whether the part is made, purchased or consumable, it is taken from the category or the name, for example a washer or a bearing is purchased; if the name does not tell, the card asks.
<!-- /editor -->
<!-- /scope:full -->

<!-- bom_prices -->
For the motor BOM, **Price / motor** is the cost for one motor for that line: one-piece price multiplied by **Per motor**. It is not the price of one piece. For a **per order** row, the cost line is not multiplied by the number of motors. **Line total ({count} pcs)** is the production-order line amount: for an ordinary line it is the stored per-motor amount times **Order qty**; for a **per order** line it is the stored batch amount once. **Currency** and **Note** describe that cost row. The separate **Assembly cost** summary is per motor and is added to the per-motor total.

In **Tooling**, **Unit price** is for one piece and **Line total (qty x price)** uses the tooling quantity.
<!-- /bom_prices -->

<!-- edit -->
To place an order from BOM rows, choose parts, set quantities and use **Order this part** / **Make order**. Draft positions can be changed and saved; placing an order writes its procurement status.

**File set of a circuit board.** A circuit board is ordered from a recorded set: the files of one revision that belong together (Gerber, drill, BOM, placement and the rest). Open the part in **BOM** and use **Record the file set** in **Board file set**. A recorded set never changes; a new revision gets a new set, and replaced files go to the archive.

**Ask the assistant for the file set.** For example "record the files of revision 1.2", "is the set of the board complete?" or "leave the schematic out". The card lists the files the application found for that revision and the files it left out, each with the reason. **Leave out**, **Take in** and **Mark as not changed** (a file of an older revision that still holds) correct the proposal; **Record the file set** writes it. Without a Gerber file nothing is recorded. A board with several assembly variants is set up on its own page, because a person has to say which file belongs to which variant. The assistant uploads no files.

**Ask the assistant to enter a price or the assembly cost.** "One shaft costs 12.50 EUR", "the assembly costs 85 EUR per motor". The price is the price of one piece; the application works out **Price / motor**. The card shows the price as it is now and as it will be; **Save** writes it. The price of a part in a placed order is changed in that order, not here.
<!-- /edit -->



