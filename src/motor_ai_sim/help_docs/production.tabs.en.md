# Production: tabs

<!-- scope:full -->
Tabs are shown according to your production access.

- **3D**: choose a part or assembly step to inspect its available model; drag to rotate, scroll to zoom, and use **Home** to fit the view.
- **Specification**: in motor productions, view the motor specification; **Download table** saves it as an Excel file (.xlsx). Use the test sheet controls to download a sheet; use the embedded Configure view to inspect a proposed setup. Specification values are not edited here.
<!-- order_reader -->
- **Orders**: review production orders.<!-- edit --> Order editors can create a draft, edit draft positions, record a shop purchase, or manage order status. Unsaved draft changes prompt before leaving.<!-- /edit -->
<!-- /order_reader -->
<!-- order_reader -->
- **Quotes**: review supplier quote states and counts.<!-- edit --> Compare offer amounts, quantity breaks, lead time, minimum order quantity, tooling charge and validity. Select **Copy to cost** to apply a chosen unit price to the part cost row.<!-- /edit -->
<!-- /order_reader -->
- **Tooling**: review total tooling/fixture quantities and their drawings or STEP models.
- **Assembly process**: expand or collapse **Assembly Graph**, fit or zoom the view, and select a step to see its process sections, documents and parts. The process document can be viewed or downloaded as PDF.
- **Timeline**: use **Month**, **Week** or **Day** zoom, filter to **Only Late / At Risk parts**, or download a PNG. <!-- editor -->Staff can freeze the schedule baseline.<!-- /editor --> The dates, the status and the progress of a phase can be changed by asking the assistant in this chat: "assembly started yesterday", "testing is 40 % done"<!-- editor -->, "design from 1 to 20 March", "move the whole plan by a week", "the first article is approved"<!-- /editor -->. The card shows each field as it is now and as it will be; nothing is written before you press **Save**. A factory enters what happened (start, end, status, progress) in ordering, assembly and testing; the plan is kept by the production editors. Milestones that the application sets itself cannot be undone here.
- **Documents**: search by name or part; filter by topic, part or revision; use **New since** links to focus on recent files. Current files are for work. Superseded files are reference only. Factory members can download available files individually or use **Download all (ZIP)**.<!-- editor --> The assistant in this chat can rename a file, put it under another topic, or put an old file into the archive: "the housing drawing belongs to Drawings", "drawing A is replaced by drawing B". Check the card, then press **Save**. Nothing is deleted: the old file stays in the archive. A file of a released revision is replaced only by a new revision.<!-- /editor -->
- **Certification**: review certificates and evidence for the production.<!-- editor -->Production editors can add or update evidence.<!-- /editor -->
- **Checklist**: review generated production checks, change an item's status and evidence, and export the list to Excel. A changed requirement returns that item to **To confirm**. The assistant can fill in status and note: "items 3 to 7 are done", "the insulation test is done, note: 1000 V, 1 s". Check the card, then press **Save**. A document as evidence is attached on the tab itself.
- **Tests**: switch among **Parameters**, **Free-run** and **Loads** to review static measurements, no-load runs and load tests.<!-- editor --> The assistant in this chat can enter static measurements: "resistance 1-2 is 35.2 mΩ, 2-3 is 35.1 mΩ at 22 °C", "weight 1.25 kg". Say the unit; the card shows each value in the unit it is stored in, and **Save** adds the test. Tables of free-run and load tests are entered on the page.<!-- /editor -->
- **Discussion**: open the general or part thread, add a message, or reply to a message.<!-- editor -->Production editors can resolve or reopen a remark.<!-- /editor --><!-- editor --> The assistant can set the state of a remark: "remark 4 is fixed in revision 1.2", "remark 7 is answered". A remark that is not agreed needs your own answer, so it is written on the page.<!-- /editor -->
- **Changes**: review published revision summaries and their files. <!-- editor -->Production editors can publish a revision using **Review and send revision {rev}**, then choose **Publish {rev}** or **Publish {rev} and mail now** in the preview. The revision is published immediately; notifications normally go in a daily digest, while the mail-now action requests immediate delivery when available.<!-- /editor --> Members can acknowledge revisions.

The page remembers the last open tab in this browser. The personal **To confirm** panel may appear above the tabs when this account has files or changes to answer. <!-- editor -->Production editors can expand a revision status line to see each member's answer and disagreement reasons.<!-- /editor -->
<!-- /scope:full -->

<!-- scope:parts -->
On the tabs available to your account, **BOM** shows accessible parts, **Documents** shows accessible files, and **Checklist**, **Discussion** and **Changes** show applicable production information.

<!-- own_quotes -->
In **Quotes**, enter or update an offer for assigned parts: set quantity breaks, currency, lead time, minimum order quantity, tooling charge, validity and note, then select **Save**. Attach an offer file after saving. Under **My orders**, use **Enter price** or **Edit** on a line. **Import quotation file** opens extracted values for review; confirm to save them. Use **Submit prices** to send entered prices into the order, and **Submit again** after a change.
<!-- /own_quotes -->
<!-- /scope:parts -->


