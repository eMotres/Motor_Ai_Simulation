# Controller

What it is for: the inverter that drives the motor: transistor losses, junction temperature, current ripple and the efficiency from the supply to the shaft. Engineering staff only.

It needs an Electromagnetic result of the loaded operating point. **Run without a motor** opens the page with typed values instead.

Controls:
- **Solve** takes a stored result when the settings are the same (**from history**); **Recompute** always calculates. **+ Add to comparison** puts the result into the table of variants.
- The settings save themselves with the loaded configuration shortly after each change; **Save now** does it at once.
- Power stage: **Device**, **Topology**, **Coil split**, **Devices / switch**, the PWM method, **Dead time**, **Carrier** and **DC link** (empty = nominal voltage of the battery).
- **MOSFET cooling**: a liquid cold plate with coolant, flow and inlet temperature, or forced or still air with area, wind speed and ambient temperature. A value marked "from Thermal" follows that tab until you type your own.
- **Device catalogue**: compare and choose transistors; **Fits board** keeps only those that fit.

Results: **Inverter losses** and their split, inverter efficiency, **Wall-to-shaft efficiency**, the hottest junction against its limit, **DC-link ripple**, **PWM ripple** with **Phase-current THD**, the check against **Datasheet limits**, the **Power schematic** and the currents of **One electrical period**.

Warnings:
- A line above the results says that the settings no longer match them: press **Solve**.
- PASS, WARNING and FAIL refer to the datasheet of the chosen transistor; "not judged" means a value is missing there.
- The extra loss that PWM causes inside the motor is calculated in Electromagnetic 2D with the inverter drive, not here.

Usual order: run Electromagnetic 2D, choose device and carrier, set the cooling, **Solve**, compare two or three variants.
