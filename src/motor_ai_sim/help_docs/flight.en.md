# Flight

What it is for: flying a multirotor in simulation with a computed motor and a propeller, to see whether they hold it: attitude, position, currents, bus voltage and energy. Engineering staff only.

Controls:
- **Vehicle**: the **Motor** and the **Propeller**.
- **Frame**: the rotor layout (4, 6 or 8 rotors), arm length, mass without the battery, inertia and drag area. Beside each value choose where it comes from: Placeholder, Measured or CAD.
- **Battery**: cell chemistry, cells in series and capacity.
- **Controller**: current-loop bandwidth and the power of the avionics.
- **Mission**: hover, go to a point, or a helix, with duration, time step, start tilt and the values of the chosen path.
- **Fly** starts, **Stop** ends it. A long flight runs as a batch job; the page shows its place in the queue and its progress.

Results: tiles for the largest attitude error, position error, lowest bus voltage, peak phase and bus current, energy used, mean power, hover speed and the endurance at that power; charts of attitude, position, rotor speed, current, voltage and torque margin over time.

Warnings:
- "Fix the marked fields first.": a value is missing or out of range.
- Placeholder values are not data: a result with them only shows the method.
- "A motor reached its torque limit": the motor is too small for this mission, or the vehicle too heavy.
- Steps outside the computed motor map are counted in their own tile: the more there are, the less certain the result.
- A flight interrupted by a server restart has to be started again.

Usual order: choose motor and propeller, enter the real frame values and their source, hover first, then the mission, then read the torque margin and the lowest voltage.
