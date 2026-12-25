# Motors

What it is for: the catalogue of the motors your account may open. Blocks are one stamped sheet each (family, diameter, slots and poles); every row in a block is one motor with its continuous point.

Controls:
- **▶** on a row, or a click anywhere on the row: loads that motor at its default mode and opens it in **Configure** (accounts that may edit the shared catalogue land in **Geometry**). It is disabled while the motor has no computed points.
- **?** beside a name: how to read the name, and the materials.
- **⋮** (**Motor actions**) on a row: **Datasheet (xlsx)**, **Report (Word)** and **Report (PDF)**. The list may be longer, it depends on your rights. A motor without saved points gives no datasheet.
- A click on a column title sorts by it; again reverses the order; the third time brings the catalogue order back.
- The line at the top: the application, the project filter, and **My filters** with **＋ Save the current filters…**. **Clear** beside the count removes the filters.
- **My motors** appears above the catalogue once you have own copies: load, rename or delete a copy. Copies that somebody opened for all are under **Shared by others**.

Results: each row shows power, torque, speed, efficiency, ripple, battery, phase current, cogging and mass at the continuous point. The mass is the whole motor.

Warnings:
- **No computed points yet**: the motor exists, but nothing has been simulated, so it cannot be loaded.
- No motors at all: ask MOTRES for access, or use **Start a project** / **Open Projects** on the page.
- Empty after filtering: **Clear filter**.
- "The server does not answer": wait a moment and press **Retry**.

Usual order: filter by application, compare the rows, press **▶**, then try values in **Configure** and look at the motor in **3D model**.
