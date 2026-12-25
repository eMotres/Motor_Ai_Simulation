# Configure

What it is for: trying values on the loaded motor and reading at once what it would deliver. No simulation runs here: the numbers are scaled from the simulated points of that motor.

Controls:
- **Preset**: a stored mode of the motor, for example rated or peak. It restores every value of that mode.
- Build: **Stack length**, **Turns / slot**, **Wire thickness**, **Winding connection**.
- **Operating point**: **Phase current (rms)** and **Speed**. A motor cooled by its propeller also has a **Propeller** block.
- **Drive**: sine or PWM; PWM offers only the transistors and frequencies already computed for this motor.
- **Battery & voltage match**: cells in series and cell voltage; **Reset to machine pack** goes back.
- **Reset to reference** returns everything to the loaded motor.
- **Save configuration** keeps the current state under **Saved configurations**, where you apply, rename or delete it. Green is the best value of a column, red the worst.

Results: tiles for torque, power, mass, efficiency (battery to shaft), losses, temperatures and voltages, and the charts under **Performance across speed**. Hover a tile for its explanation.

A motor that has only its simulated points shows one button per point with the stored thermal and mechanical results. Its sliders are disabled; "-" means not computed.

Warnings:
- "No configurator model for …": this motor cannot be tuned yet; its stored results are in **Motors**.
- A red "Refused: …" line says which limit stops the point. Lower the current or the speed, or choose another variant.

Configure never changes a project's specification. A project member who cannot edit it tests values here and writes a recommendation in the project's **Messages**.

Usual order: load a motor in **Motors**, choose a preset, move one value at a time, save the variants, compare them in the table.
