import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DIAGRAM_FORMAT, STANDARD_LAYERS, parseDiagram } from '../projectDiagram.ts';
import { arrange, closeGroups, neededHeight, withPorts } from '../diagramLayout.ts';
import { routeWires } from '../routeWires.ts';
import { diagramWords, worded } from '../diagramWords.ts';
import { diagramSvg } from '../diagramSvg.ts';
import { KINDS } from '../kindIcons.ts';
import { documentTitle, schemaId, shownSchema } from '../../../modules/development/schemas.ts';
import { holdUnsaved, mayLeave } from '../../../lib/unsavedPage.ts';

const server = (name) => readFileSync(new URL(`../../../../../src/motor_ai_sim/development/${name}.py`, import.meta.url), 'utf8');
const box = (id, more = {}) => ({ id, title: id, x: 0, y: 0, w: 220, h: 90, placed: false, status: 'open', params: [], open: [], ...more });
const chain = (n, more = {}) => ({ format: DIAGRAM_FORMAT, title: 'T', revision: '', layers: STANDARD_LAYERS, groups: [], nodes: Array.from({ length: n }, (_, i) => box(`n${i}`)),
  edges: Array.from({ length: n - 1 }, (_, i) => ({ id: `e${i}`, from: `n${i}`, to: `n${i + 1}`, layer: 'dc' })), ...more });
const spread = (d) => [Math.max(...d.nodes.map((n) => n.x + n.w)) - Math.min(...d.nodes.map((n) => n.x)), Math.max(...d.nodes.map((n) => n.y + n.h)) - Math.min(...d.nodes.map((n) => n.y))];
const apart = (d) => d.nodes.every((a, i) => d.nodes.slice(i + 1).every((b) => a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y));

test('the seven kinds of links and the kinds of blocks are those of the server', () => {
  const layers = [...server('project_schema').matchAll(/\{"id": "(\w+)", "title": "([^"]+)", "color": "(#\w+)",( "power": True,)? "line": "(\w+)", "kind": "(\w+)"\}/g)];
  assert.deepEqual(STANDARD_LAYERS.map((l) => [l.id, l.title, l.color, !!l.power, l.line, l.kind]), layers.map((m) => [m[1], m[2], m[3], !!m[4], m[5], m[6]]));
  const kinds = [...server('project_schema_facts').matchAll(/^((?:[A-Z]+, )*[A-Z]+) = ("[^\n]+")$/gm)].flatMap((m) => [...m[2].matchAll(/"(\w+)"/g)].map((x) => x[1]));
  for (const k of ['battery', 'motor', 'gearbox', 'load', 'switch', 'other']) assert.ok(kinds.includes(k), k);
  for (const k of KINDS) assert.ok(kinds.includes(k), `${k} has an icon and is unknown to the server`);
});

test('blocks without a place are arranged for the shape of the page and do not cover one another', () => {
  const wide = parseDiagram(arrange(parseDiagram(chain(6)), false, 3)), tall = parseDiagram(arrange(parseDiagram(chain(6)), false, 0.5));
  assert.ok(spread(wide)[0] > spread(wide)[1], 'a wide page: from left to right');
  assert.ok(spread(tall)[1] > spread(tall)[0], 'a phone: from top to bottom');
  assert.ok(apart(wide) && apart(tall));
});

test('a long diagram goes on in a next row, a short one stays in one', () => {
  const one = arrange(parseDiagram(chain(6)), true, 3); assert.equal(new Set(one.nodes.map((n) => n.y)).size, 1);
  const d = chain(40, { groups: Array.from({ length: 4 }, (_, i) => ({ id: `g${i}`, title: `G${i}`, x: 0, y: 0, w: 0, h: 0 })) });
  d.nodes.forEach((n, i) => { n.group = `g${Math.floor(i / 10)}`; });
  for (const room of [1.9, 0.55]) {
    const long = arrange(parseDiagram(d), true, room), [w, h] = spread(long);
    assert.ok(Math.max(w, h * room) < 4500, `${w} by ${h}`);                        // 40 blocks in one row: more than 12000
    assert.ok(apart(long) && apart({ nodes: long.groups }));
    for (const n of long.nodes) { const g = long.groups.find((x) => x.id === n.group); assert.ok(n.x >= g.x && n.y >= g.y && n.x + n.w <= g.x + g.w && n.y + n.h <= g.y + g.h, n.id); }
  }
});

test('a new block joins a diagram without moving the others', () => {
  const placed = arrange(parseDiagram(chain(3)));
  const more = { ...placed, nodes: [...placed.nodes, box('new')] };
  const after = arrange(more);
  for (const n of placed.nodes) { const m = after.nodes.find((x) => x.id === n.id); assert.deepEqual([m.x, m.y], [n.x, n.y], n.id); }
  assert.ok(apart(after));
});

test('a block is high enough for its title and its values', () => {
  const facts = [1, 2, 3, 4].map((i) => ({ key: `k${i}`, text: `${i} V` }));
  assert.ok(neededHeight(box('a', { facts })) > neededHeight(box('a')));
  assert.ok(neededHeight(box('a', { title: 'a very long name of a module that takes two lines at least' })) > neededHeight(box('a')));
});

test('a closed group stands for its blocks, and links end at it', () => {
  const d = chain(3, { groups: [{ id: 'g', title: 'G', x: 0, y: 0, w: 0, h: 0, placed: false }] });
  d.nodes[1].group = 'g'; d.nodes[2].group = 'g';
  const closed = closeGroups(arrange(parseDiagram(d)), new Set(['g']));
  assert.ok(!closed.nodes.some((n) => n.id === 'n1' || n.id === 'n2'));
  assert.deepEqual(closed.edges.map((e) => [e.from, e.to]), [['n0', 'g']]);
});

test('the picture holds the title, every block and every link, and escapes a text', () => {
  const words = diagramWords((k) => k);
  const d = chain(2); d.nodes[0].title = '<script>x</script>'; d.edges[0].label = '48 V';
  const laid = worded(withPorts(arrange(parseDiagram(d))), words);
  const { svg, width, height } = diagramSvg(laid, routeWires(laid), words, { title: 'A & B' });
  assert.ok(width > 0 && height > 0 && svg.startsWith('<svg'));
  assert.ok(svg.includes('A &amp; B') && svg.includes('48 V') && !svg.includes('<script>'));
});

test('ids, names and the diagram shown first', () => {
  assert.equal(schemaId('My Wiring!', []), 'my-wiring');
  assert.notEqual(schemaId('My Wiring', ['my-wiring']), 'my-wiring');
  assert.match(schemaId('接线图', []), /^[a-z0-9]+(-[a-z0-9]+)*$/);
  assert.notEqual(schemaId('main', ['main']), 'main');
  assert.equal(documentTitle('Rig_system.diagram.json'), 'Rig system');
  const list = { schemas: [{ id: 'main' }, { id: 'wiring' }], first: 'wiring' };
  assert.equal(shownSchema(list, 'main'), 'main'); assert.equal(shownSchema(list, 'gone'), 'wiring'); assert.equal(shownSchema({ schemas: [], first: null }, null), null);
});

test('a page with unsaved changes asks once before it is left', () => {
  const had = globalThis.window; const on = new Set();
  globalThis.window = { addEventListener: (n) => on.add(n), removeEventListener: (n) => on.delete(n) };
  try {
    assert.equal(mayLeave(() => { throw new Error('nothing to ask'); }), true);
    const free = holdUnsaved('Q'); let asked = '';
    assert.equal(mayLeave((q) => { asked = q; return false; }), false); assert.equal(asked, 'Q');
    assert.equal(mayLeave(() => true), true); assert.equal(mayLeave(() => false), true);
    assert.ok(on.has('beforeunload')); free(); assert.equal(on.size, 0);
  } finally { if (had === undefined) delete globalThis.window; else globalThis.window = had; }
});
