# Simulations > Electromagnetic 3D

What it is for: the magnetic field in 3-D: leakage at the stack ends, the end turns, the field along the shaft. Administrators only.

Solid parts and volume mesh: Mesh > 3D.

The page:
- **From 2-D**: motor, point, temperatures, materials, winding. Read only; links lead to where they are changed.
- Orange bar: what changed in 2-D since.
- **Solve**: magnets only, one rotor angle, or a full period, which gives torque, ripple, voltages, inductances, demagnetisation and losses.
- **3-D settings**: **Quick** and **Final** fill every value; each can be changed. A grey field is not used (see its tip).
- **Expected**: time, memory, elements.
- **Start**, **Cancel**, time left. It goes on when the page is closed.
- **Runs of this motor**: "outdated": 2-D has changed since. **Copy link** names motor and run.

The picture:
- The first menu picks the field; one that the run does not hold is grey. Demagnetisation: per cent of Br left, the worst of the turn.
- **Surfaces**, **Sections**, **Mesh**, **Air**, **Arrows**, **Lines** switch what is drawn.
- **Sections**: planes X, Y, Z, a free plane, a cylinder, a cut sector, a cut box. "Unrolled" draws the cylinder as a map. **End face**: the field in front of the stack.
- **Arrows** stand in the parts and in the air: coarse, medium, fine.
- The scale is automatic, logarithmic or fixed. **Picture** saves the view.

Numbers, above the picture: the 3-D value, below it the stored 2-D value of the same point and the difference. A value not calculated in 3-D is named, never a zero; total and efficiency need a converged run with every part. Beside the picture: one curve over the period, chosen from its list, and its harmonics. Below: losses as bars, thin bar 2-D. A ripple read at fewer than 96 rotor angles is not final.

Problems:
- "No 2-D numbers": the stored 2-D run is missing or of another geometry or point.
- "not converged": do not use the numbers.

Usual order: 2-D point, Quick run, Final run.
