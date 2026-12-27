# Simulations > Flow and heat (CFD)

What it is for: the air in the gap between rotor and stator and in the slot openings, and the heat it carries, calculated cell by cell. Every other heat path (end turns, outside, holders) keeps today's formulas. Staff only. Results change nothing in the motor or in the Thermal tab.

**From 2-D**: motor, operating point, speed, current, losses and cooling air, changed on their own tabs.

**Settings of the run**:
- Air speed (0 = closed ends), air temperature, rotor speed.
- **Fineness**: Coarse for a first look, Medium for a result, Fine to prove a result.
- **Coupled with the losses**: temperatures and losses in turn until they no longer change. Open motors only so far.
- **Expected**: time and memory, measured on earlier runs, counted from the start. A waiting order says since when and how many are before it.
- **Start** and **Stop**. One run per person; it goes on when the page is closed.

**Results**: the runs of this motor, newest first. "Motor changed": the result belongs to an earlier build. "Preview": a coarse coupled run, not a result. "Not checked": nobody has compared a motor of this shape before.

The picture: choose the quantity, switch Motor, Sections, Surfaces and Stream lines, move or tilt the sections, set the colour range.

Numbers: **What is it worth?** says whether all checks passed, **Checks of the calculation** lists them. When one fails or is missing, the page shows no numbers. Then come temperatures beside those of the application, losses, rounds, heat paths and inputs with their sources. Passed checks are not a measurement.

Problems:
- "no flow solver is connected" or "has not answered since": stored results are shown, no new runs now.
- "lies outside of what this calculation was checked for": this motor or speed cannot be ordered yet.
- A rotor with a sleeve cannot be calculated yet.
- No current in the operating point: order the flow alone or compute the point first.

Usual order: Electromagnetic, Thermal, a Coarse run, then Medium with the coupling on.
