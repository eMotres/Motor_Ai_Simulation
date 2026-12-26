# 3D

What it is for: the magnetic field of the motor solved in three dimensions, to see what the 2-D simulation cannot show: the leakage at the ends of the stack, the end turns, the field along the shaft. Administrators only.

Sub-tabs:
- **Geometry**: the solid parts of the solved sector; switches for conductors, the end-turn band and the magnetisation arrows.
- **Mesh**: the volume mesh, with edges and air.
- **Simulation**: starts the 3-D runs and shows their fields, numbers and losses.

Simulation, from top to bottom:
- **From 2-D**: motor, point, current, current angle, speed, temperatures, materials and winding. They are read only here; the links lead to the tab where each is changed.
- An orange bar appears when something was changed in 2-D after the run on the screen. It names the change; **Run again** starts a new run.
- **3-D settings**: only what exists in 3-D. **Quick** and **Final** fill every value; each can be changed. A grey field is not used by this kind of solve or by the present solver; its tip says which.
- **Expected**: time, memory and elements, scaled from a measured run that the tip names. "memory not measured" means that nobody has measured it for this kind of solve.
- **Start** and **Cancel**, then the stage and the time left. One 3-D run is in work at a time. A run goes on when the page is closed.
- **Runs of this motor**: pick one to see it; "outdated" means that the 2-D side has changed since.

The picture:
- The first menu picks the field: flux density, field strength, margin of the magnets to the knee, losses. A field that a run does not hold is grey.
- **Surfaces**, **Sections**, **Air**, **Arrows** and **Lines** switch what is drawn. The value under the pointer is shown beside it.
- **Sections** below the picture: planes X, Y, Z, a free plane with a handle, a cylinder, a cut sector and a cut box; several at once. "Unrolled" draws the cylinder as a map from 0° to 360°, usually in the air gap.
- The scale is automatic, logarithmic or fixed. **Picture** saves the view as a file.

Numbers on the right: the 3-D value, the stored 2-D value of the same motor at the same point, and the difference. "not calculated in 3-D yet" means that this run or the present solver gives no such value; it is never a zero. A total is shown only when every part has been calculated.

Problems:
- "Run this point in 2-D first": a run with current needs the position of the d axis, which comes from the 2-D run of the same point.
- "No 2-D numbers": the stored 2-D run is missing or belongs to another geometry or point.
- "not converged": do not use the numbers; try a finer mesh or more steps.

Usual order: run the point in 2-D, start a Quick run, look at the field, then a Final run if the number matters.
