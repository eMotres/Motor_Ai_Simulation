# Simulations > Electromagnetic 2D

What it is for: the FEM transient of the loaded machine at one operating point: torque and ripple, back-EMF, losses, resistance and inductance, field maps and animation.

The header's last item is the mode of the loaded configuration: pick another to load its point and results; "+ new mode" saves the current point as one.

Left, top to bottom:
- Presets: "Optimization" for searching (48 steps per electrical period, 1 gap row), "Simulation" for final values (96 steps or more, 2 gap rows). Settings changed by hand read "Custom". Below: steps, gap rows and expected time or frames.
- Run, then Stop. After a Stop the next run asks "Resume the stopped run?": Continue keeps the finished frames, Start fresh recomputes.
- Operating Point: Motor or Generator (braking torque), current, speed, current angle, coil and magnet temperature, magnet grade, battery.
- Settings; a row shows its value and opens on a click:
  - Winding: connection, star or delta, 3 or 6 phases.
  - Current shape: "Sine current", "Target T / P" (the current is fitted to a torque or power), "BLDC 120", "Custom I". PWM is set in the Controller tab.
  - Mesh, Steps and gap, Demagnetisation, End winding.
  - Coupled with thermal: repeats EM and thermal until the temperatures settle; cooling comes from the Thermal tab. Drive: sine current, or inverter (needs a device saved in Controller). "Solve to": Steady state, Time to the limits, Continuous rating S1.

Result: the preset, steps and time of the run. "ripple not final" means fewer than 96 steps: the ripple reads 3 to 19 % too low; run the Simulation preset. Below the figures: the field ("Arrows" shows its direction), and one chart from a list (torque, currents, voltages); under them the losses and the harmonics of that chart. "Turn the rotor" opens the field animation. "History" opens one of the last 10 stored runs. "out of date" means the inputs changed after the run.

For coupled runs set the cooling on Thermal first.

A short line under the button says why a run did not happen.
