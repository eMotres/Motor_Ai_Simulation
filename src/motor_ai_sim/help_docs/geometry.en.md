# Geometry

What it is for: the dimensions of the loaded machine and its 3-D view. Engineering staff only.

The switch **Active | Full** (shared with Materials) chooses what you see: Active = the simulated cross-section, Full = the whole motor with housing, bearings and screws.

Active, controls:
- The parameter table. Typed values are a draft; changed rows get a coloured edge. **Recalculate** (or Enter in a field) builds the machine from them.
- **Help: dimensions**: a drawing of what each name means.
- "die" beside a name: changing this value makes another stamped sheet. A lock: the die is locked, unlock it in **Motors**.
- **Optimizable**: whether Optimization may vary the value. The chart icon adds it to a sweep.
- The line above the table says whether changes save themselves into the motor ("auto-saved") or stay a working copy ("read-only"). **Overwrite this motor** and **Save as new…** store it by hand.

Full, controls:
- **CAD parameters**: values marked **CAD only** change the 3-D model and the mass, not the simulation. **Bearing card** picks the bearing. **Save and rebuild** checks the values and builds the model on the server; the old model stays visible meanwhile.
- The part tree: **Isolate**, **Hide**, **Show All**.

The **Files** menu exports and imports what the switch shows: Fusion CSV and FreeCAD for Active; STEP, BOM (CSV or XLSX), the full parameter set and the FreeCAD model for Full. An import lists the changes first. Locked items open the NDA form.

Warnings: "This cross-section cannot be solved…" and "Value not accepted — nothing was saved" name the value to correct. "The model would not build with these values:" keeps the last good model. **Model out of date**: press **Rebuild now**.

Usual order: change one or two values, **Recalculate**, look at Mesh, run Electromagnetic 2D, then save.
