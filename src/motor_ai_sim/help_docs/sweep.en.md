# Optimization

What it is for: letting the application vary the machine and find better variants. Administrators only.

The menu at the top chooses the method: **Optimize** (searches by itself), **Sweep study** (computes every combination of the chosen values) or **DOE / Importance** (shows which values matter most).

Controls:
- **Optimization Variables**: "+ Add optimization variable" lists the values marked Optimizable in Geometry, the load angle and the phase current. Each one has a minimum, a maximum and, in a sweep, a step. **Undo** and **Redo** work here. Every method keeps its own set. "⚠ die" means that applying the result makes another stamped sheet.
- Optimize: the limit for torque ripple, **Explore** or **Refine**, **Run** and **Stop**. The line below says how many evaluations it will take. **Fast 2D search** ranks by a short solve; the best get the full calculation, shown and saved. **Apply DOE importance** drops the values that hardly matter.
- Sweep study: **Run sweep**, with the number of points on the button. Above 40 points it is slow.
- DOE / Importance: the number of samples (at least 10), the band around the present values, **Run DOE**.

Results: Optimize compares the present design with the optimized one and offers **Apply to design**, a check with a finer calculation (**Verify at 6× & apply**) and **Save as Compare point**. The sweep draws efficiency against torque per mass: click a point, then **Apply**; the table can be exported. DOE shows a bar per variable. **Saved runs** keeps the earlier ones.

Warnings:
- An optimisation point is a preliminary number (fewer steps, one gap row). Compute the chosen design again with the Simulation preset before you report it.
- Ripple from an optimisation run is too low; use it to rank, not as a value.
- "Not enough successful points to fit the model": widen the band or fix the failing geometry.

Usual order: DOE for importance, Optimize with the values that matter, a check of the best point, then compare it with the original at two currents.
