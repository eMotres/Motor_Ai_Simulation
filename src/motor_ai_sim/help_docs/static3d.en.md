# 3D

What it is for: the magnetic field in three dimensions: leakage at the ends of the stack, the end turns, the field along the shaft. Administrators only.

Sub-tabs: **Geometry** (the solid parts), **Mesh** (the volume mesh), **Simulation** (runs, fields, numbers, losses).

Simulation:
- **From 2-D**: motor, point, current, angle, speed, temperatures, materials, winding. Read only; the links lead to where they are changed.
- An orange bar names what changed in 2-D since; **Run again** repeats it.
- **Solve**: magnets only; one rotor angle with the current; full period: the rotor turns, and the run gives torque, ripple, back-EMF, inductances, demagnetisation and losses.
- **3-D settings**: only what exists in 3-D. **Quick** and **Final** fill every value; each can be changed. A grey field is not used (see its tip).
- **Expected**: time, memory and elements, scaled from a measured run that the tip names.
- **Start**, **Cancel**, stage and time left. One 3-D run at a time; it goes on when the page is closed.
- **Runs of this motor**: "outdated" means that the 2-D side has changed since.

The picture:
- The first menu picks the field, the same maps as in 2-D. One that the run does not hold is grey. Demagnetisation: per cent of Br left, after a full period the worst of the whole turn.
- **Surfaces**, **Sections**, **Mesh** (of this run), **Air**, **Arrows**, **Lines** (flux lines) switch what is drawn.
- **Sections**: planes X, Y, Z, a free plane with a handle, a cylinder, a cut sector, a cut box; several at once. "Unrolled" draws the cylinder as a map from 0° to 360°.
- The scale is automatic, logarithmic or fixed. **Picture** saves the view.

Numbers: the 3-D value, the stored 2-D value of the same point, the difference. "not calculated in 3-D yet" is never a zero. A total needs every part. The torque ripple is read at the rotor angles of the run; fewer than 96 give no final value.

Problems:
- The first run at one rotor angle of a motor starts with a short 2-D solve that finds the d axis; a full period finds it by itself.
- "No 2-D numbers": the stored 2-D run is missing or belongs to another geometry or point.
- "not converged": do not use the numbers; a note says what did not settle: the field, the magnets, or the torque against the work of the currents. Try a finer mesh.
- A run is refused, with the reason, when it could not feed the point: a current that is no sine, a winding set switched off, parallel paths with different voltages, a layout that does not fit the slots.

Usual order: the point in 2-D, a Quick run, then a Final run if the number matters.
