# Simulations > Mechanical 3D

What it is for: the strength and the natural modes of any part or assembly given as a STEP file, calculated in the solid. Staff with the simulation UI. The rotor of the loaded motor is on Mechanical 2D.

Top row:
- **Project** and **Part**: STEP files of the project's 3-D models, documents and motors, or **Upload STEP**.
- **Run**: "New run", or one made before. **Copy as new** starts a new one from its set-up. "Internal" or "Project sees it" says who sees the run; a click changes it.
- **Run** starts the calculation, **Stop** ends it.

Set-up, left:
- A material for every body.
- **Supports**: fixed face, bolts, free along the face, free in one direction.
- **Loads**: force, torque, pressure, weight, temperature change, remote mass. Loads of the same load case act together.
- **Joints**: bodies that touch are one piece unless a joint is given.
- **Mesh and modes**: the element size and the number of natural modes.
- **Engine or drive**: which running speeds shake a natural mode.
Faces and holes are picked by a click in the view.

Results: the picture of stress, safety factor, displacement or a mode; tiles with the first mode, the safety factor on yield, the averaged stress and the largest movement; what the supports carry; the check of the run.

How to read them:
- Every run is made on two meshes. "depends on mesh": that number is not settled yet.
- "sharp edge, no end value": the stress there grows with every finer mesh.
- "Outdated": the STEP file changed after the run; copy the run and calculate again.
- Not included: bolt preload, sliding and opening of joints, fatigue.

Usual order: project, part, materials, supports, loads, **Run**, then the two meshes, then the numbers.
