# System diagram of a project

A system diagram shows all modules of a machine on one page with their power supply and signals, and the values behind each of them.

## Where it lives
It is an ordinary project document named `<name>.diagram.json`. There is no separate store and no new route: who may see it, internal
marking, editions and the archive are those of the Documents tab. The tab shows a diagram button beside such a file. A link that
stays valid over editions: `/projects/<id>/documents?item=<name>.diagram.json`.

From the Documents tab a diagram is opened for reading only; a new upload with `replaces` is a new edition. The view itself can edit (move
blocks, draw wires, change texts, add and delete) for a page that gives it `canEdit` and `save`.

`ProjectDiagramView` fills the box it stands in, so it can also be a part of a page; `ProjectDiagramDialog` is the same view full screen.

Closed project data: a real diagram is never committed to this repository.

## Format `project-diagram-1`
`web/src/components/diagram/projectDiagram.ts` is the definition; `parseDiagram` refuses a faulty file and names the place.

| Part | Fields |
|---|---|
| root | `format`, `title`, `revision`, `note?`, `layers`, `groups`, `nodes`, `edges`; at most 2 MB |
| layer | `id`, `title`, `color` (`#rrggbb`), `power?`: true for layers that carry supply; `line?`: `solid`, `dashed` or `dotted` |
| group | `id`, `title`, `x`, `y`, `w`, `h`, `project?`: a frame behind the blocks |
| node | `id`, `title`, `subtitle?`, `x`, `y`, `w`, `h`, `status`, `project?` (id of the project with its specification), `params` (`[[name, value]]`), `note?`, `open` (open points) |
| edge | `id`, `from`, `to`, `fromPort`, `toPort`, `layer`, `label`, `both?` (two directions), `status`, `params`, `note?`, `open`, `mismatch?`: lines saying which values of the two sides do not fit (warning mark) |

`status` is `decided`, `open` (a proposal) or `gap` (not solved: drawn dashed, or `?` before the label when the layer has its own line style). Ports are `l1..l7`, `r1..r7`, `t1..t7`, `b1..b7`: side and
place along it. Wires are not stored as lines: `routeWires.ts` leads them around the blocks each time.

A click on a block shows its values and lights its own wires and its supply back to the source over the `power` layers.
A click on a wire shows the wire alone. The chips at the top switch layers off and on.

This is a drawing with data, not a simulation: Simulations > Schemas stays the place for calculated graphs.
