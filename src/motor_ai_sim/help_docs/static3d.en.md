# 3D

What it is for: the magnetic field in three dimensions: leakage at the ends of the stack, the end turns, the field along the shaft. Administrators only.

Sub-tabs: **Geometry** (the solid parts), **Mesh** (the volume mesh), **Simulation** (runs, fields, numbers, losses).

Simulation:
- **From 2-D**: motor, point, temperatures, materials, winding. Read only; the links lead to where they are changed.
- An orange bar names what changed in 2-D since; **Run again** repeats the run.
- **Solve**: magnets only, one rotor angle, or a full period, which gives torque, ripple, back-EMF, inductances, demagnetisation and losses.
- **3-D settings**: **Quick** and **Final** fill every value; each can be changed. A grey field is not used (see its tip).
- **Expected**: time, memory and elements, scaled from a measured run.
- **Start**, **Cancel**, stage and time left. One 3-D run at a time; it goes on when the page is closed.
- **Runs of this motor**: "outdated" means that the 2-D side has changed since.

The picture:
- The first menu picks the field. One that the run does not hold is grey. Demagnetisation: per cent of Br left, after a full period the worst of the turn.
- **Surfaces**, **Sections**, **Mesh** (of this run), **Air**, **Arrows**, **Lines** (flux lines) switch what is drawn.
- **Sections**: planes X, Y, Z, a free plane with a handle, a cylinder, a cut sector, a cut box. "Unrolled" draws the cylinder as a map.
- The scale is automatic, logarithmic or fixed. **Picture** saves the view.

Numbers: the 3-D value, the stored 2-D value of the same point, the difference. "not calculated in 3-D yet" is never a zero; a total needs every part. A ripple read at fewer than 96 rotor angles is not final.

Problems:
- "No 2-D numbers": the stored 2-D run is missing or belongs to another geometry or point.
- "not converged": do not use the numbers. A note says what did not settle; try a finer mesh.
- A run is refused, with the reason, when it cannot feed the point: a current that is no sine, a winding set switched off, parallel paths with different voltages.

Usual order: the point in 2-D, a Quick run, then a Final run if the number matters.
