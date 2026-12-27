"""Flow and heat (CFD): the stored results, the settings of a run, and the way a run reaches the flow solver.

``result``    reads a result folder (format ``flow-result`` v1, written by ``simulation.flow``) and says whether it may be shown as a result
``store``     the folders of the results and of the runs under the shared root
``settings``  cases, fineness, limits, and the expected time and memory (from measured runs only)
``today``     what the application itself says about the duty: losses by part and temperatures
``host``      carries out ONE run folder with a fixed command; standard library only, because it also runs outside the application
``runs``      start, progress, stop, and filing of a finished result

OpenFOAM is not part of the application's image.  This package never starts a container and knows no docker socket: see ``host``.
"""
