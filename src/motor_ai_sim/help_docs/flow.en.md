# Simulations > Flow and heat (CFD)

What it is for: the air in the gap between rotor and stator and in the slot openings, and the heat it carries, calculated cell by cell instead of with today's formulas. Staff only. Results are stored beside the motor and change nothing in it or in the Thermal tab.

**From 2-D** shows the motor, the operating point, speed, current, losses and cooling air. They are changed on their own tabs.

**Settings of the run**:
- Air speed (0 = the ends of the gap are closed), air temperature, speed of the rotor.
- **Fineness**: Coarse for a first look, Medium for a result, Fine to prove a result.
- **Coupled with the losses**: on, temperatures and losses are calculated in turn until they no longer change; off, the flow only. For open motors only so far.
- **Expected**: time and memory, measured on earlier runs.
- **Start** and **Stop**. One run of yours at a time; it goes on when the page is closed.

**Results**: the runs of this motor, newest first. "Motor changed": the result belongs to an earlier build. "Preview": a coarse coupled run, not a result. "Not checked": nobody has compared a motor of this shape before.

The picture: choose the quantity, switch Motor, Sections, Surfaces and Stream lines, move or tilt the sections, set the range of the colours.

Numbers: **What is it worth?** lists the checks. When one fails or is missing, the page shows no numbers. Then come temperatures beside those of the application, losses by part, the rounds of the coupling, where the heat goes, and the inputs with their sources. Passed checks are not a measurement.

Problems:
- "no flow solver is connected" or "has not answered since": stored results are shown, new runs are not possible now.
- "lies outside of what this calculation was checked for": this motor or speed cannot be ordered yet.
- A rotor with a sleeve cannot be calculated yet.
- No current in the operating point: order the flow alone or compute the point first.

Usual order: the point in Electromagnetic and Thermal, a Coarse run, then a Medium run with the coupling on.
