# 3D

What it is for: the magnetic field solved in three dimensions, to see what 2-D cannot show: leakage at the ends of the stack, the end turns, the field along the shaft. Administrators only.

Sub-tabs: **Geometry** (the solid parts), **Mesh** (the volume mesh), **Simulation** (runs, fields, numbers, losses).

Simulation:
- **From 2-D**: motor, point, current, angle, speed, temperatures, materials, winding. Read only; the links lead to where they are changed.
- An orange bar names what changed in 2-D after the run; **Run again** repeats it.
- **3-D settings**: only what exists in 3-D. **Quick** and **Final** fill every value; each can be changed. A grey field is not used; its tip says why.
- **Expected**: time, memory and elements, scaled from a measured run that the tip names.
- **Start**, **Cancel**, stage and time left. One 3-D run at a time; it goes on when the page is closed.
- **Runs of this motor**: "outdated" means that the 2-D side has changed since.

The picture:
- The first menu picks the field, the same maps as in 2-D: flux density |B|, current density J, eddy currents, loss density, demagnetisation (per cent of Br left). One that the run does not hold is grey. The flux lines of 2-D are the switch **Lines**.
- Demagnetisation is that of the rotor position of the run, not the worst of a whole period.
- **Surfaces**, **Sections**, **Air**, **Arrows**, **Lines** switch what is drawn; the value under the pointer is shown beside it.
- **Sections**: planes X, Y, Z, a free plane with a handle, a cylinder, a cut sector, a cut box; several at once. "Unrolled" draws the cylinder as a map from 0° to 360°.
- The scale is automatic, logarithmic or fixed. **Picture** saves the view.

Numbers: the 3-D value, the stored 2-D value of the same point, the difference. "not calculated in 3-D yet" is never a zero. A total needs every part.

Problems:
- The first run with current of a motor starts with a short 2-D solve that finds the d axis.
- "No 2-D numbers": the stored 2-D run is missing or belongs to another geometry or point.
- "not converged": do not use the numbers; try a finer mesh.

Usual order: the point in 2-D, a Quick run, then a Final run if the number matters.
