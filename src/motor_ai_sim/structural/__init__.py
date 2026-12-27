"""Strength of any part: static stress and the first natural modes of one part or a bonded assembly given as STEP.

    geometry   reads a STEP once: bodies, faces with their signatures, the triangles the page shows (child process, OpenCASCADE)
    faces      finds the picked faces again in another revision of the STEP
    mesher     quadratic tetrahedra on that geometry (child process, gmsh; never beside Intel MKL)
    fem, constraints, linsolve, solve
               the calculation (child process)
    analysis   both meshes, their comparison, mass and power per mass; what the page and the report read
    arrays     the binary file of the result the page draws
    picture, report
               the pictures and the one-page PDF
    setup      what a run may contain, checked before anything starts
    orders     engine orders and blocked speeds: the table of speeds from the modes (pure, no FEM)
    runs       the runs of a project on disk
    child      the one entry of the child processes, with their limits

Additive: nothing here is read by the motor calculations and nothing of theirs is changed.
"""
