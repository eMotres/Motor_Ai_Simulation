# SolidCraft model standard

One SolidCraft model per motor carries the values of the application and is to become the source of the 3-D view, the production model and the
geometry of the calculations. This page says what a model must look like; `motor_ai_sim.cad.solidcraft_check` checks it. Model files are private
data and are never stored in this repository.

## Rules (the word in brackets is the rule name in the checker's output)

1. **Names** [`keys`, `old names`]. User parameters carry the application's geometry keys, the left side of `config/fusion_param_map.yaml`. An old Fusion name may stay
   only as a formula of the key (`stator_up_r = stator_diameter / 2`), never with a value of its own.
2. **Values** [`values`]. They equal the die with the overrides of the configuration.
3. **Every key drives the model** [`drives`, `follows`]. A changed key changes bodies and breaks no step (tried with 3 % of a size; a model that
   holds only 1 % gets a warning that names the steps: the bigger change may be a motor that cannot be built). Exceptions: `wire_parallel` (electrical only); `slot_hs` (the calculation does not read it);
   `wire_spacing_y` in a model with round wire (`wire_od` = the diameter with the copper area of `wire_width` x `wire_height`, plus enamel; turns touch);
   `shaft_height` (wall of the stand-in shaft of the calculation, the model draws the real shaft; reported as a note);
   `sleeve_thickness`, `magnet_lamination` and `rotor_fill_r` while they are 0. A `slot_hs` other than the catalogue is a warning only; so is a second strand
   (`wire_split`) or a second wire that does not fit into the slot. With another `motor_length` or `stator_diameter` the check names the bodies that stay in
   place: only bought parts and what sits on them may be there. Counts that come from slots, poles or coils are formulas, not typed numbers.
4. **Geometry outside the key map** [`keys`]. If the calculation draws something else (`wire_omit`, `magnet_flat`, `magnet_width`,
   `magnet_pocket_clearance`, `rotor_rib_root_fillet_r`, outer notches off), the model has a parameter of the same name.
5. **Components** [`components`, `counts`, `size`]. One `Stator` with one body, one `Rotor`, one `Magnet` (placed once per pole), one `Coil` (placed once per coil).
   There is no `Core`: the sheet pack is the Stator.
6. **History** [`history`, `sketches`]. Sketches and steps are kept and solve without errors, every joint holds its parts. Only bought parts are finished bodies.
7. **Speed** [`speed`]. A full rebuild takes at most 30 s on the server. A pattern never repeats a face offset: offset and chamfer one small body, pattern
   the bodies, then join them.
8. **Clearances** are parameters of their own (`offset_rotor`, `offset_core`, ...). They belong to the 3-D model only; with 0 the section is the calculated one.
9. **Coils.** Round wire is drawn over its insulation. The copper area of a calculation comes from the catalogue, not from the coil bodies.
10. **Version** [`program`]. Models are checked with the version pinned in `cad/solidcraft.py`; a newer one is used after all models pass with it.
    A STEP of every accepted model is kept beside it.

Not checked by the program yet: materials and colours of the bodies, rules 8 and 9.

## Use

    export SOLIDCRAFT_CLI=/path/to/solidcraft-cli
    python -m motor_ai_sim.cad.solidcraft_check --model M.sc --die "<die>" --config <config> --dies-dir <folder> --rebuild --probe all

`--probe all` changes every key alone and takes it back (a count by one, a size by 3 %); it takes minutes, so name keys (`--probe slot_height,air_gap`) to split it.
The model and the catalogue are only read. Exit code: 0 no errors, 1 errors, 2 the model or the motor could not be read.

## Files of a model
`python -m motor_ai_sim.cad.solidcraft_build model.json out/` writes `model.step`, `view.glb` and `manifest.json`;
`python -m motor_ai_sim.production.solidcraft_compare out/model.step present.step` lists the bodies that differ from the present assembly.
Bodies below 20 mm3 (wires) get a coarser mesh and no outlines in the
view; the STEP is exact.

On the servers a worker makes these files for the newest version of every stored model: `cad/solidcraft_queue.py`
in its own image `deploy/Dockerfile.solidcraft`, started by `deploy/systemd/motres-solidcraft.service`. A stored version without files is
the request; there is no other one. Result: `shared/cad_editor/files/<model>/<version>/`; `shared/cad_editor/models` is mounted read-only.

One model can serve several configurations that differ only in parameter values. Its `model.json` then names them all, `config` is the one the
stored model stands at: `"config": "L12", "configs": {"L12": {"motor_length": "12 mm"}, "L20": {"motor_length": "20 mm"}}`. Every configuration
gives the same parameters. The files are made for each of them, in `<version>/configs/<config>/`, and again when a value changes; the page
shows those of the open configuration. An entry without `configs` works as before. A wrongly written entry gets no files; the worker's log says why.

- One build at a time per server (file lock). It has nothing in common with the FreeCAD queue: neither waits for the other.
- Limits: 1 cpu, 5 GB, no network, not root, read-only except the output folder, 15 minutes per build. Measured with 937 bodies:
  54 s, peak 0.94 GB; the largest so far, a 200 mm motor: peak 4.0 GB at the STEP and at the packed copy.
- A build that breaks is `failed` with the reason in words and is not repeated by itself; other models go on. A build cut off three
  times (out of memory) is `failed` too. Again: store a better version, or `solidcraft_queue retry MODEL VERSION`.
- The files of the five newest versions with files stay per model. They can be deleted at any time and are made again for the newest.

Geometry > Full shows administrators the switch "Present / SolidCraft" and the STEP of the shown version (stamped and logged like every
STEP). Everybody else sees the present model only, and the server refuses the files to them.
