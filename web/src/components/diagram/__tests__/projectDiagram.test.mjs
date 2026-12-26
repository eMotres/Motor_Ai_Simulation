import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DIAGRAM_FORMAT, freshId, isDiagramFile, paramsToText, parseDiagram, textToParams, traceNode, withoutNode } from '../projectDiagram.ts';

const doc = () => ({ format: DIAGRAM_FORMAT, title: 'T', revision: 'rev 1',
  layers: [{ id: 'power', title: 'Power', color: '#b91c1c', power: true }, { id: 'can', title: 'CAN', color: '#1d4ed8' }], groups: [{ id: 'g', title: 'G', x: 0, y: 0, w: 10, h: 10 }],
  nodes: ['cell', 'fuse', 'drive', 'board', 'other'].map((id, i) => ({ id, title: id, x: i, y: 0, project: 'ugv-battery', params: [['U', '90 V']], open: ['x'] })),
  edges: [{ id: 'a', from: 'cell', to: 'fuse', layer: 'power' }, { id: 'b', from: 'fuse', to: 'drive', layer: 'power', both: true }, { id: 'c', from: 'board', to: 'drive', layer: 'can' }, { id: 'd', from: 'cell', to: 'other', layer: 'power' }] });

test('a saved diagram reads back exactly the same', () => {
  const once = parseDiagram(doc());
  assert.deepEqual(parseDiagram(JSON.parse(JSON.stringify(once))), once);
  assert.equal(once.edges[1].both, true);
  assert.ok(!('mismatch' in once.edges[0]) && !('line' in once.layers[0]));
  const more = doc(); more.layers[1].line = 'dotted'; more.edges[2].mismatch = ['99.4 V battery, 60 V controller'];
  const d = parseDiagram(more); assert.equal(d.layers[1].line, 'dotted'); assert.deepEqual(d.edges[2].mismatch, more.edges[2].mismatch);
});

test('a faulty document is refused with the place of the fault', () => {
  const bad = (change, where) => { const d = doc(); change(d); assert.throws(() => parseDiagram(d), { message: where }); };
  bad((d) => { d.format = 'x'; }, 'format');
  bad((d) => { d.edges[0].to = 'nobody'; }, 'edges[0].to');
  bad((d) => { d.edges[0].layer = 'none'; }, 'edges[0].layer');
  bad((d) => { d.edges[0].fromPort = 'r99'; }, 'edges[0].fromPort');
  bad((d) => { d.nodes[1].id = 'cell'; }, 'nodes: duplicate id');
  bad((d) => { d.nodes[0].x = 'left'; }, 'nodes[0].x');
  bad((d) => { d.nodes[0].project = '//evil.example'; }, 'nodes[0].project');
  bad((d) => { d.layers[0].color = 'url(x)'; }, 'layers[0].color');
  bad((d) => { d.layers[0].line = 'wavy'; }, 'layers[0].line');
  bad((d) => { d.edges[0].mismatch = 'x'; }, 'edges[0].mismatch');
  assert.throws(() => parseDiagram(null)); assert.throws(() => parseDiagram([]));
});

test('a chosen module lights its own wires and its supply back to the source, not the other consumers', () => {
  const lit = traceNode(parseDiagram(doc()), 'drive');
  assert.deepEqual([...lit.edges].sort(), ['a', 'b', 'c']);
  assert.deepEqual([...lit.nodes].sort(), ['board', 'cell', 'drive', 'fuse']);
});

test('deleting a block deletes its wires; new ids are free; values survive the text box', () => {
  const d = withoutNode(parseDiagram(doc()), 'fuse');
  assert.deepEqual(d.edges.map((e) => e.id), ['c', 'd']);
  assert.equal(freshId('wire', ['wire_1', 'wire_3']), 'wire_2');
  const p = [['Voltage', '78.4 V: empty'], ['Fuse', '200 A']];
  assert.deepEqual(textToParams(paramsToText(p)), p);
});

test('only *.diagram.json is a diagram, and every string exists in both languages', () => {
  assert.ok(isDiagramFile('UGV_system.diagram.json')); assert.ok(!isDiagramFile('a.json')); assert.ok(!isDiagramFile('diagram.json.zip'));
  const loc = (l) => JSON.parse(readFileSync(new URL(`../../../locales/${l}/development.json`, import.meta.url), 'utf8')).diagram;
  assert.deepEqual(Object.keys(loc('zh-CN')).sort(), Object.keys(loc('en')).sort());
  const src = readFileSync(new URL('../ProjectDiagramView.tsx', import.meta.url), 'utf8');
  for (const [, k] of src.matchAll(/t\('diagram\.([A-Za-z]+)'/g)) assert.ok(loc('en')[k], k);
});

test('wires go around the blocks, keep their ports, and two parallel wires do not lie on each other', async () => {
  const { portPoint, routeWires } = await import('../routeWires.ts');
  const n = (id, x, y) => ({ id, title: id, x, y, w: 100, h: 80 });
  const d = parseDiagram({ format: DIAGRAM_FORMAT, title: '', revision: '', layers: [{ id: 'p', title: 'P', color: '#000000' }], nodes: [n('a', 0, 0), n('wall', 200, 0), n('b', 400, 0)],
    edges: [{ id: '1', from: 'a', to: 'b', fromPort: 'r3', toPort: 'l3', layer: 'p' }, { id: '2', from: 'a', to: 'b', fromPort: 'r5', toPort: 'l5', layer: 'p' }] });
  const routes = routeWires(d); const wall = d.nodes[1]; const lines = [];
  for (const e of d.edges) {
    const { points, clear } = routes.get(e.id); assert.ok(clear);
    assert.deepEqual(points[0], portPoint(d.nodes[0], e.fromPort)); assert.deepEqual(points.at(-1), portPoint(d.nodes[2], e.toPort));
    for (let i = 1; i < points.length; i += 1) {
      const [[ax, ay], [bx, by]] = [points[i - 1], points[i]]; assert.ok(ax === bx || ay === by, 'right angles');
      assert.ok(Math.max(ax, bx) <= wall.x || Math.min(ax, bx) >= wall.x + wall.w || Math.max(ay, by) <= wall.y || Math.min(ay, by) >= wall.y + wall.h, 'crosses the block');
      if (ay === by && Math.min(ax, bx) < 250 && Math.max(ax, bx) > 250) lines.push(ay);
    }
  }
  assert.equal(new Set(lines).size, 2);
});
