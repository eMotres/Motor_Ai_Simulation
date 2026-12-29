# Model editor

Administrators use a computer to open and change a motor's stored CAD model in SolidCraft. Phones and tablets show a notice.

Usual order:
- Choose a model on the right. The current motor's model is selected first.
- **Open model** downloads the editor once (about 107 MB).
- Compare parameters; change one or press **Use application values**.
- Write a note and **Save version**. Existing versions remain.

**Versions** lists numbers, times, authors and notes. Open an older version to inspect it; **Return to this version** makes a new copy.

Leaving with unsaved changes asks first.

Problems:
- Grey parameters have a tip explaining why.
- If opening fails, read the editor's message and open again.

In a project, staff open the SolidCraft model directly. **Customer models** opens the uploaded STEP revisions, visibility settings, and downloads; close it to return to the same editor. If there is no SolidCraft model, the current uploaded or generated view opens instead. Customers keep their model choices.

For an assembly, the row lists the assembly and the parts you may open. A part opens its own latest SolidCraft design and editing turn. If the assembly pins an older version, the row states which one it uses. Return to **Assembly** to see the whole model. Save or discard changes before switching.

**Whole assembly** opens the assembled model for looking in SolidCraft. Its own design remains visible while the assembled view is being prepared. Press **Section** to cut on the XZ plane through the axis; press again to clear it. This section is not saved. For other planes and saved sections, use Inspect, Section Analysis in SolidCraft. The assembled view cannot be saved. Choose **Edit** for the model's own design and editing turn.

An administrator can use the model row menu to check **Customers see this model**. When unchecked, only staff and project engineers who are not OEM accounts can open it. An older view is identified in the row if the newest version could not be built; the (i) gives the build reason.
