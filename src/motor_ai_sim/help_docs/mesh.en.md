# Mesh

What it is for: the 2-D element mesh the electromagnetic solver uses, and the settings that decide its accuracy. Engineering staff only.

Controls:
- **Preset**: a stored set of steps per period, gap rows and mesh. It is chosen only here; the other tabs show a chip that leads here. "Custom" means a value was changed by hand. Use the Optimization preset while optimising and the Simulation preset for every final point.
- **Max element size** and **Min element size**; the range fits the loaded motor.
- **Rotor angle**: preview only, it does not affect results.
- **Outer air ring** and **Air element size**: the air around the machine.
- **Air-gap fidelity (layers/side)**: element rows on each side of the middle of the gap. One row for optimisation, two for final points, not more.
- **Template iron (deterministic)** and **Geometry-driven mesh (fillets)**: how the iron is meshed. The second one switches the first one on.
- **Per-part element size (mm)**: iron, magnets and outer air; an empty field is automatic, **reset** clears them.
- **Wire cell**: the element size inside a wire, as a part of its height.
- **Symmetry**: the full machine or the smallest repeating sector. A sector gives the same result faster.

There is no build button: every change rebuilds the mesh and is saved by itself.

Results: the mesh picture with one colour per region, the count of elements per region and **Mesh stats**. Drag turns, Shift and drag moves, the wheel zooms.

Warnings: "waiting for the API" keeps the settings locked until the server has answered. A finer mesh makes a run much longer; compare two motors only with the same preset.

Usual order: load the motor, choose the preset, look at the gap and the tooth tips, then run Electromagnetic 2D.
