# Simulations > Electromagnetic 3D

What it is for: the magnetic field in 3-D: leakage at the stack ends, the end turns, the field along the shaft. Administrators only.

The page:
- **From 2-D**: motor, point, temperatures, materials, winding. Read only.
- **Solve**: magnets only, one rotor angle, or a full period, which gives torque, ripple, voltages, inductances, demagnetisation and losses.
- **3-D settings**: **Quick** and **Final** fill every value; each can be changed. Grey: not used.
- **Start**, **Cancel**, time left. It goes on when the page is closed.
- **Runs of this motor**: "outdated": 2-D has changed since; a point name: a run of that point. **Copy link** names motor and run.

The picture:
- The first menu picks the field; one that the run does not hold is grey. Demagnetisation: per cent of Br left, worst of the turn; an undamaged magnet is pale.
- The line above the picture gives the weakest place of the magnets, else the largest value; **Show** cuts the motor there and zooms in.
- **Surfaces**, **Sections**, **Mesh**, **Air**, **Arrows**, **Lines** switch what is drawn.
- **Sections**: planes X, Y, Z, a free plane, a cylinder, a cut sector, a cut box. "Unrolled" draws the cylinder as a map. **End face**: the field in front of the stack.
- The winding shows field, current and loss too, on its own scale where needed; older runs lack them: run again. **Section** cuts the motor.
- **Arrows** stand in the parts and in the air: coarse, medium, fine.
- Scale: automatic, logarithmic, fixed. **Picture** saves the view.

Numbers, above the picture: the 3-D value, below it the stored 2-D value and the difference. What is not calculated is named, never a zero. Beside the picture: one curve over the period, from a list, and its harmonics. Below: losses, thin bar 2-D. A ripple from fewer than 96 angles is not final.

Problems:
- "No 2-D numbers": the stored 2-D run is missing or of another geometry or point.
- "not converged": do not use the numbers.

Usual order: 2-D point, Quick run, Final run.
