# Production: orders

<!-- scope:full -->
<!-- order_reader -->
Orders are associated with parts from the production's **BOM**. Members who can open the **Orders** tab can review the order list, drawings and goods receipts. The order number and procurement details are also reflected on relevant BOM rows.
<!-- /order_reader -->
<!-- /scope:full -->

<!-- bom_prices -->
**Price / motor** is the cost of one motor's BOM line, not a piece price. In **Tooling**, **Unit price** is per piece. **Assembly cost** is one value per motor, added to per-motor cost and multiplied by order quantity.
<!-- /bom_prices -->

<!-- prices -->
Accounts with order-price visibility can see purchase amounts on orders. **Price history** shows changes and their reasons. The manufacturer does not see the production owner's margin.
<!-- edit -->
Once an order is placed, its prices are the BOM prices, scaled by the BOM quantity per motor. The price field in the BOM is then locked and shows the order number: change the price in the order. When the order is cancelled or reverted to a draft, the last price stays in the BOM and can be edited there.
<!-- /edit -->
<!-- /prices -->

<!-- edit -->
**Create and place an order.** In **BOM**, choose parts or categories, choose a quantity and select **Order this part** / **Make order**. You can leave the manufacturer unselected and choose **Not chosen yet – save as draft**. The app creates an Excel list and a ZIP of available drawings/models. In **Place the order**, review the message and email preview. **Place, post the message and send the e-mail** records the order and sends the shown email; **Place and post the message** records the order without email. Nothing is sent before you choose one of those actions. The email may be sent without the supplier having an email saved by entering **To** in the preview.

**Manufacturers.** There is no separate page for managing manufacturers in a production. In the order panel under **BOM** (it opens when parts are chosen), **+ Add manufacturer** adds a company to this production's list and saves it in the Directory for the administrators to review; **Remove from this production** takes a company added here off the list, and orders already made keep it. The details of a saved company (name, contact, e-mail) are changed by an administrator: offer a ticket with the company and the correction.

**Ask the assistant to prepare an order.** In this chat write what is needed, for example "order the CNC parts for 4 motors" or "order everything that is not ordered yet". The application finds the positions in the BOM and shows a card: quantity per motor, spares, the supplier if one is known, positions without a drawing, and what is already in another order. Stock is shown but not subtracted. **Create the draft** makes a draft order, nothing is sent; the draft is then placed in **Orders**. "Cancel order PO-..." or "place the order" opens that order; the person presses the button there.

**Ask the assistant to change a draft.** For example "make it 8 shafts in PO-...", "add the magnets", "take the cover out of the draft", "for 6 motors instead of 4", "one spare of each" or "the supplier is ...". The card shows old and new; **Save the change** writes it, **Do not change** leaves the draft as it is. A total typed by hand stays when the number of motors changes, and the card says so. Only a draft can be changed this way; a placed order is opened instead.

**Ask the assistant to enter the prices of an order.** "In PO-... the shaft costs 14 EUR and the cover 3.20 EUR". The card shows each price as it is now and as it will be; **Save** writes it. For an order that is placed already, say the reason too: it is kept in the price history. The supplier is changed only while the order is a draft.

**Ask the assistant to record a purchase in a shop.** "I bought 10 screws at 3.20 EUR in the web shop yesterday", "the shop order S-1 has arrived". The card shows shop, positions, prices and state; **Save** records it among the shop orders. It is only a record: nothing is ordered or paid. A shop order is cancelled by the person on the page.

**Ask the assistant to correct the stock.** "Four bearings are on the shelf, counted today" or "two bearings used". A correction needs a reason and is kept with who made it; the stock cannot go below zero.

**Order a circuit board.** A board needs a recorded file set with a Gerber file (part page in **BOM**, **Board file set**); without it the board does not go into an order. When the board has assembly variants or its files show a warning, the application asks first: choose the variant, confirm the warnings, then the draft is made. "Order the circuit boards" in this chat does the same with **Check the boards and create the draft**. The order package holds all files of the set and a list of their checksums. Uploading them to the shop, placing and paying is done by a person.

**Shop order number.** When the shop has given its number, open the order and use **Shop order number**, or write in this chat "the shop's number for PO-... is W-123" and press **Save the number**. It is only noted: positions, files and the status of the order do not change.

**Laser nesting.** Copper plates and FR4 insulation are nested by material and thickness. Stator and rotor laminations are not laser-cut in this nesting. A material group waits if any part is missing its thickness or does not have exactly one valid DXF; nesting runs in the background, and **Make nesting again** retries it.

**Draft positions.** Use **Add position** to add parts and **Remove** to remove a line. Change quantities and select **Save changes** / **Save positions** before continuing. A placed order's positions cannot be edited; use **Revert to draft** only for an order that is not paid and has no receipt.

**Order states.** **Mark as ordered** writes the manufacturer, date, quantity and order number to procurement status. **Mark as paid** is only a status mark. **Cancel order** requires a reason and keeps the cancelled order in the list. **Delete draft** removes a draft only.

**Send to supplier.** After placing an order, **Send to supplier** opens a preview of recipient, CC, subject, text, files and delivery mode. Review the preview and choose **Send**; a repeat send asks for confirmation with **Send again**. A failed or unavailable mail service does not undo the placed order. Files in the package use the current revision.

Authorized order editors can create, edit, place, mark paid, cancel or delete orders, subject to the order state. **Fill from invoice** / **Upload invoice (PDF, xlsx, photo)** proposes extracted order values; review and select **Confirm selected** or **Confirm all** before applying. Lines marked **Matched by name: check** need review; unmatched lines are not applied.
<!-- /edit -->

<!-- scope:full -->
<!-- order_reader -->
<!-- receipt_editor -->
**Receive goods.** On the page of a placed order type the quantity that came beside the position and press **Receive**; **Received on** sets the day (today by default). Never more than ordered; a delivery in parts is received in parts. Type only the good pieces here. Damaged ones are entered on the page of the part in **BOM** and stay to come: **Record Incoming Receipt** has **Accepted** and **Rejected**, which together must equal the delivered quantity.
<!-- /receipt_editor -->

**Ask the assistant to record a delivery.** In this chat write what came, for example "the shafts came", "5 of the covers arrived yesterday" or "everything of PO-... is here". The card shows the order, the day, and for each position what comes in now and how much of the ordered quantity that makes. **Record the receipt** writes it; **Do not record** closes the card. When several orders wait for the part, the application asks which one is meant. A purchase in a shop is a shop order of its own: say that the shop order has arrived.
<!-- /order_reader -->
<!-- /scope:full -->

<!-- scope:full -->
**Who can do what.** The owner of the production and administrators can do everything. A named member of the manufacturer (OEM) who was given the orders right can also create, change, place, mark paid, cancel and delete orders. Other members can only look, as far as their access allows. If the person asking cannot do something, say who can; never promise an action the rights block does not allow.
<!-- /scope:full -->
