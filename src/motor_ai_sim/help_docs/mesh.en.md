# Mesh

What it is for: the element mesh the electromagnetic solver uses, and the settings that decide its accuracy. Engineering staff only.

Sub-tabs: **2D**, the cross-section with its settings, and **3D** (administrators only), the volume mesh.

2D, controls:
- **Preset**: a stored set of steps per period, gap rows and mesh. It is chosen only here; the other tabs show a chip that leads here. "Custom" means a value was changed by hand. Use the Optimization preset while optimising and the Simulation preset for every final point.
- **Max element size** and **Min element size**; the range fits the loaded motor.
- **Rotor angle**: preview only.
- **Outer air ring** and **Air element size**: the air around the machine.
- **Air-gap fidelity (layers/side)**: element rows on each side of the middle of the gap. One row for optimisation, two for final points, not more.
- **Template iron (deterministic)** and **Geometry-driven mesh (fillets)**: how the iron is meshed.
- **Per-part element size (mm)**: iron, magnets and outer air; an empty field is automatic, **reset** clears them.
- **Wire cell**: the element size inside a wire, as a part of its height.
- **Symmetry**: the full machine or the smallest repeating sector. A sector gives the same result faster.

Every change rebuilds the mesh and is saved.

2D, results: the mesh picture with one colour per region, the count of elements per region and **Mesh stats**. Drag turns, Shift and drag moves, the wheel zooms.

3D: the mesh Electromagnetic 3D uses for this motor, built without a calculation. One for Quick and Final; a typed size builds it again, **Standard** undoes that. It opens cut across the shaft, with the air of the gap and the slots; **Air gap** goes there. Under **Mesh**: elements, elements across the air gap and across thin iron, memory of a run.

Warnings: "waiting for the API" keeps the settings locked until the server has answered. Compare two motors only with the same preset.

Usual order: load the motor, choose the preset, look at the gap and the tooth tips, then run Electromagnetic 2D.
