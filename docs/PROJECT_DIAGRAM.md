# System diagram of a project

A system diagram shows all modules of a machine on one page with their power supply and signals, and the values behind each of them.

## Where it lives
Tab Schemas of every project, right after Specification: `/projects/<id>/schemas`, one diagram: `?item=<diagram id>`. Until somebody
saves one, the diagram of the whole system (`main`) is made from the tree of projects at each reading and says so.

`schemas.json` beside the project record holds the present version of every diagram, `schemas_history.jsonl` every saved version. A
saved diagram holds references (`part`, `role`); names, stage, values and what does not fit are filled in at each reading, by the rights of
the reader. A part the reader may not open is not in the answer at all, in no version.

| Call | What |
|---|---|
| `GET /api/projects/{id}/schemas` | the diagrams, and the `*.diagram.json` documents that can be taken over |
| `GET .../schemas/{schema_id}` | one diagram and its versions; `/versions/{revision}` an earlier one |
| `PUT .../schemas/{schema_id}` | save: `revision` (the version it was made from, 0 for a new one), `name`, `note`, `internal`, and one of `diagram`, `document`, `version` |
| `PATCH .../schemas/{schema_id}` | `name`, `first`, `archived`, `internal` |

Saving needs the right to upload documents of the project. 409: somebody saved in between, nothing is written. 422 names the place of the
fault. A new diagram of staff or of an agent account is internal unless the call says `internal: false`; one taken from a document is what the
document is. Nothing is deleted.

A `*.diagram.json` among the documents is still opened from there for reading.

Closed project data: a real diagram is never committed to this repository.

## Format `project-diagram-1`
`web/src/components/diagram/projectDiagram.ts` is the definition; `parseDiagram` refuses a faulty file and names the place.

| Part | Fields |
|---|---|
| root | `format`, `title`, `revision`, `note?`, `layers`, `groups`, `nodes`, `edges`; a document at most 2 MB, a saved diagram 512 KB |
| layer | `id`, `title`, `color` (`#rrggbb`), `power?`: true for layers that carry supply; `line?`: `solid`, `dashed` or `dotted` |
| group | `id`, `title`, `x`, `y`, `w`, `h`, `project?`: a frame behind the blocks |
| node | `id`, `title`, `subtitle?`, `x`, `y`, `w`, `h`, `status`, `project?` (id of the project with its specification), `params` (`[[name, value]]`), `note?`, `open` (open points) |
| edge | `id`, `from`, `to`, `fromPort`, `toPort`, `layer`, `label`, `both?` (two directions), `status`, `params`, `note?`, `open`, `mismatch?`: lines saying which values of the two sides do not fit (warning mark) |

`status` is `decided`, `open` (a proposal) or `gap` (not solved: drawn dashed, or `?` before the label when the layer has its own line style). A saved block may carry `part` (a project of the tree) or `role` (a box a motor's own specification
describes) instead of a text, a group `part`; without `x` and `y` the page arranges it, without ports a link takes the nearer side, without
`layers` the seven standard kinds apply (`dc`, `phases`, `shaft`, `signal`, `sensor`, `cooling`, `fixing`). Ports are `l1..l7`, `r1..r7`, `t1..t7`, `b1..b7`: side and
place along it. Wires are not stored as lines: `routeWires.ts` leads them around the blocks each time.

A click on a block shows its values and lights its own wires and its supply back to the source over the `power` layers.
A click on a wire shows the wire alone. The chips at the top switch layers off and on.

This is a drawing with data, not a simulation: Simulations > Schemas stays the place for calculated graphs.
