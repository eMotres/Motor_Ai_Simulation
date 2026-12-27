"""What the calculation of the air gap was held against so far: which motors, and between which numbers.  Data only.

No number of a result comes out of this file: it decides which orders are refused (``AREA``, ``SLOWEST``) and what a result may be called (``SHAPES``, ``PATTERNS``: another motor is
"not checked").  So it does not count in the number of the solver, and a new comparison does not make older results those of another solver.  The same file stands twice, beside the solver
(``simulation/flow``) and beside the page (``flow_runs``), because either may be there without the other.  A case comes first, then its line here.

Each of these motors was calculated on two meshes at least, each with every check of today passed, beside published measurements and exact solutions of simpler gaps:

    ends     slots/poles  calculated as   clearance mm  stack in clearances
    open     12/14        12 and 14       0.25          48, 96               12 and 14 poles: 0.2 % apart, on both meshes
    open     12/14        12              0.20          50
    open     24/28        24              0.30          40
    open     24/20        24              0.65          77
    closed   12/14        14              0.25          a slice: the length does not enter
    closed   24/28        28              0.30          a slice
"""
# The kind of flow, lowest and highest: outside the flow itself may be another one, and an order is refused.   mm, m/s of the rotor surface, m/s of the air in front, then numbers without unit
AREA = {"open": {"clearance": (0.20, 0.65), "surface": (8.0, 54.0), "air": (5.0, 19.0), "reynolds": (100.0, 1575.0), "taylor": (225.0, 22300.0), "mach": (0.0, 0.3)},
        "closed": {"clearance": (0.25, 0.30), "surface": (0.0, 16.5), "reynolds": (0.0, 205.0), "taylor": (0.0, 905.0), "mach": (0.0, 0.3)}}
SLOWEST = 100.0                                    # rpm: the slowest turning case; one that stands still is another calculation
# The motors, lengths in clearances, lowest and highest.  Nothing in the equations ends at these numbers: another shape is calculated too, with the same checks inside its run, but it says so.
SHAPES = {"open": {"stack": (40.0, 96.0), "opening": (10.7, 11.4), "mouth": (3.1, 10.7), "recess": (0.40, 1.23)}, "closed": {"opening": (10.9, 11.4), "mouth": (5.0, 9.1), "recess": (0.40, 1.0)}}
ROUNDING = 0.005                                   # of the lengths above
# slots, poles -> poles of the calculated flow that were held against the true ones.  Open ends are calculated on two slots, and only a whole number of poles fits over them.
PATTERNS = {"open": {(12, 14): 12}, "closed": {(12, 14): 14, (24, 28): 28}}
# The whole motor in the wash: the flow along its outside is one more, told by the Reynolds number of the stator's diameter at the air speed that today's formulas count with.
#     lower end    a blunt cylinder along the stream: measured heat of front, side and rear (Wiberg and Lior 2005)
#     upper end    an open motor behind its propeller, against its recorded warm-up on a test stand
OUTSIDE = {"around": (1.0e5, 1.6e5)}
