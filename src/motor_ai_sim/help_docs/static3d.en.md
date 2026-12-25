# 3D

What it is for: the static field of the magnets in three dimensions, to see the leakage at the ends of the stack that the 2-D simulation cannot show. Administrators only.

It solves one repeating sector and one half of the length, without current. It gives no torque under load.

Sub-tabs:
- **Geometry**: the solid parts of the sector; switches for conductors, the end-turn band and the magnetisation arrows.
- **Mesh**: the volume mesh, with edges and air.
- **Fields**: the flux density or the demagnetisation field on the parts.

Controls:
- The mesh fidelity: coarse for a first look, fine for a number.
- **Solve** starts the calculation and shows the expected time; **cancel** stops it. A solved machine is kept and opens at once the next time.
- "nonlinear iron": leave it on for rotors with spoke magnets.
- "cut z" and "cut θ" cut the picture open; "repeat" and "mirror z" only copy the picture, they compute nothing.

Results: the field pictures and a status line with the mesh, the solving time and the share of flux that leaves the stack.

Warnings:
- "STALE": the field belongs to another machine than the one that is loaded. Solve again.
- "passport is for a different geometry": the comparison with the stored 2-D result does not hold.
- "Picard did not converge": do not use the numbers; try a finer mesh.

Usual order: load the motor, look at Geometry and Mesh, solve coarse, then solve fine if the number matters.
