# Simulations > Electromagnetic 3D

What it is for: the magnetic field in 3-D: leakage at the stack ends, the end turns, the field along the shaft. Administrators only.

Sub-tabs: **Geometry** (solid parts), **Mesh** (volume mesh), **Simulation** (runs, fields, numbers, losses).

Simulation:
- **From 2-D**: motor, point, temperatures, materials, winding. Read only; links lead to where they are changed.
- An orange bar names what changed in 2-D since; **Run again** repeats it.
- **Solve**: magnets only, one rotor angle, or a full period, which gives torque, ripple, voltages, inductances, demagnetisation and losses.
- **3-D settings**: **Quick** and **Final** fill every value; each can be changed. A grey field is not used (see its tip).
- **Expected**: time, memory and elements, scaled from a measured run.
- **Start**, **Cancel**, time left. One run at a time; it goes on when the page is closed.
- **Runs of this motor**: "outdated": 2-D has changed since. **Copy link** names motor and run.

The picture:
- The first menu picks the field; one that the run does not hold is grey. Demagnetisation: per cent of Br left, the worst of the turn.
- **Surfaces**, **Sections**, **Mesh**, **Air**, **Arrows**, **Lines** switch what is drawn.
- **Sections**: planes X, Y, Z, a free plane, a cylinder, a cut sector, a cut box. "Unrolled" draws the cylinder as a map.
- The scale is automatic, logarithmic or fixed. **Picture** saves the view.

Numbers: the 3-D value, the stored 2-D value of the same point, the difference. "not calculated in 3-D yet" is never a zero; total and efficiency need a converged run with every part, and the page lists what they leave out. A ripple read at fewer than 96 rotor angles is not final.

Problems:
- "No 2-D numbers": the stored 2-D run is missing or of another geometry or point.
- "not converged": do not use the numbers. A note says what did not settle; try a finer mesh.
- A point that 3-D cannot feed is refused with the reason.

Usual order: the point in 2-D, a Quick run, then a Final run.
