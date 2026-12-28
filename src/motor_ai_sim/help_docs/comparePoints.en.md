# Compare

What it is for: a table of saved simulation results, side by side. Engineering staff only.

Rows are added elsewhere: **+ Add to Compare** on the result of Electromagnetic 2D, and the matching buttons in Mechanical 2D, Thermal 2D, Controller and Optimization.

Controls:
- **Columns**: which values the table shows, by group (operating point, mesh, geometry, mechanical and thermal inputs and results), with All, None and Reset.
- A double click on a name renames the row.
- The arrow on a row loads that geometry and operating point and goes to Electromagnetic 2D. It does not solve: press Run there.
- Tick at least two rows for the **Comparison** section. It lists only the inputs that differ and marks the best value green, the worst red.
- The bin deletes the ticked rows. With nothing ticked it deletes ALL rows; a dialog asks first.
- Reload reads the list again.

Results: one row per saved point with torque, efficiency, losses, ripple, mass and torque per mass. "*" beside a mass means the active mass, not the whole motor.

Warnings:
- Cogging values computed with different settings get no best and worst colour: compute both with the same settings first. Cogging marked "ranking only" is good for an order, not for a number in a report.
- "loaded only in part" after the arrow: load the row again before a run.
- Colours do not know the mesh preset: compare only points computed with the same one.

A fair comparison of two motors: compute each at two currents, at the same speed and with the same preset, and read efficiency against torque per mass. The motor whose line lies higher is better; among equal ones take the lower ripple.

Usual order: run two variants, add both, tick them, read the differences, load the better one.
