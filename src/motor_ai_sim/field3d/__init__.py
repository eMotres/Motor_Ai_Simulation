"""Runs of the 3-D field simulation: what the page "3D > Simulation" starts, stores, lists and draws.

``run_format``  one run = one folder (mesh, fields per rotor angle, numbers); writer, reader, checker
``pack``        the same arrays as one binary block for the browser
``inputs``      everything a run takes from the 2-D side, its checksum, and what changed since
``settings``    what belongs to 3-D only: presets, limits, the expected time and memory
``engine``      which solver answers (``static3d.engine`` when it exists, else the solvers of today)
``child``       the process that solves; the server only watches it
``store``       list, open, delete, keep the folder small
``compare``     3-D numbers beside the stored 2-D run

Nothing here writes a 2-D result, a catalogue record or an end-effect passport.
"""
