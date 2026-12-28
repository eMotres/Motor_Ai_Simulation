# Materials

What it is for: the library of materials and bought parts, and which material each part of the loaded motor is made of. Engineering staff only.

Sub-tabs: **Materials**, **Bearings**, **Lubricants**, **Wire in stock**, **Power devices**, **Propellers**.

Materials has the switch **Active | Full** (shared with Geometry).
- Active: the library tree (steel, magnets, metals, insulators, coolants and air). Select a material to see its data: the B-H curve and core loss of a steel, remanence and demagnetisation curve of a magnet, conductivity and strength of a metal. **Copy to My Materials** makes your own copy that you can **Edit**, **Save** and **Delete**. Shared materials are changed by administrators only.
- Full: every part of the motor with its material and mass. Parts that are simulated are read-only here and change in Active; the others have a list. The choice is saved with the die. **Motor mass** or **Frameless kit mass** is the whole; **Active mass (EM parts)** is only the simulated part. This view opens after the signed NDA and the check.

Bearings, Lubricants and Power devices are read-only cards: **Search** (every word must match), filters **Maker**, **Status** and **Type**. A click on a card opens its values and sources; tick two or three and press **Compare**. A letter beside a value says where it comes from: D datasheet, M measured, E estimate, ⚠ to verify.

Wire in stock: flat wire by width, thickness, insulation and quantity. Propellers: tested ones have a performance chart; the others are for geometry only.

Warnings: "Load a motor to see its parts." appears when nothing is loaded. **Motor mass (partial)** means the CAD parts are missing from the sum. Values marked as an estimate or to verify should not go into a final report without a check.

Usual order: look the material up, compare its curves, assign it, then run Electromagnetic 2D again: stored results keep the old material.
