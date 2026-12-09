// The numbers the field map viewer's colour and data path produces for a fixed payload.  fieldViewerGolden.json was captured from the viewer's
// ORIGINAL code (components/common/FieldViewer + fieldOutput + simulation/fieldView) before it moved into this module; the module must reproduce it exactly.
const r4 = (n) => (typeof n === 'number' ? Math.round(n * 1e6) / 1e6 : n);
const arr = (a) => Array.from(a, r4);

export function computeGolden(M, THREE) {
  const g = {};
  const ts = [-1, 0, 0.0625, 0.25, 0.4999, 0.5, 0.73, 1, 2];
  g.jet01 = ts.map((t) => arr(M.jet01(t)));
  g.bandColor11 = Array.from({ length: 11 }, (_, k) => arr(M.bandColor(k, 11)));
  g.bandColor3 = Array.from({ length: 3 }, (_, k) => arr(M.bandColor(k, 3)));
  g.jetPalette = [arr(M.jetPalette(11).flat()), arr(M.jetPalette(3).flat())];
  const scales = [M.linScale(2, 9, 'MPa', 'n'), M.logScale(1e3, 1e9, 'W/m3', 'n'), M.powScale(0, 100, 0.4, 'W/m3', 'n'),
    M.rankScale(Float64Array.from([1, 2, 2, 3, 5, 8, 13, 21, 34]), 'K', 'n'), M.edgesScale([0, 50, 90, 95, 100], '%', 'n')];
  const sorted = Float64Array.from([1, 2, 2, 3, 5, 8, 13, 21, 34]);
  g.scales = scales.map((s) => ({ mapping: s.mapping, bands: s.bands, vmin: r4(s.vmin), vmax: r4(s.vmax),
    edges: Array.from({ length: s.bands + 1 }, (_, k) => r4(s.edge(k))), fmt: [0.5, 12.3, 456.7, 7.8e6].map((v) => s.fmt(v)),
    norm: [-5, 0, 1, 2.5, 10, 50, 5e3, 3e8, 99, 100, 1e9].map((v) => r4(M.normaliser(s, sorted)(v))) }));
  const vertices = [[0, 0], [10, 0], [10, 10], [0, 10], [20, 0], [20, 10]];
  const triangles = [[0, 1, 2], [0, 2, 3], [1, 4, 5], [1, 5, 2]];
  const b = M.buildMeshGeometry({ vertices, triangles, scale: scales[0], valuesPerTri: [2, 4, 6, 9], classPerTri: [10, 10, 20, 20] });
  g.mesh = { position: arr(b.geometry.getAttribute('position').array), aVal: arr(b.geometry.getAttribute('aVal').array), vertexValues: arr(b.vertexValues),
    probe: { cx: arr(b.probe.cx), cy: arr(b.probe.cy), val: arr(b.probe.val), cls: Array.from(b.probe.cls) }, vMin: r4(b.vMin), vMax: r4(b.vMax) };
  const names = { 10: 'stator iron', 20: 'magnet 1' };
  const out = { id: 'x', menuLabel: 'x', label: 'x', group: 'Mechanical', scale: b.scale, geometry: b.geometry, probe: b.probe, vertexValues: b.vertexValues,
    classLabel: (c) => names[c], vMin: b.vMin, vMax: b.vMax };
  const ex = M.extremaOf(b.probe, b.vertexValues, b.geometry.getAttribute('position').array);
  g.extrema = { max: Object.fromEntries(Object.entries(ex.max).map(([k, v]) => [k, r4(v)])), min: Object.fromEntries(Object.entries(ex.min).map(([k, v]) => [k, r4(v)])) };
  g.parts = M.partsOf(out).map((p) => ({ ...p, tags: [...p.tags] }));
  const rs = M.restrictToParts(out, new Set(['magnet 1']), null);
  g.restricted = { aVal: arr(rs.geometry.getAttribute('aVal').array), vMin: r4(rs.vMin), vMax: r4(rs.vMax), scale: { vmin: r4(rs.scale.vmin), vmax: r4(rs.scale.vmax) } };
  g.partColours = ['wire coating', 'pocket air', 'air gap', 'wire enamel', 'liner', 'retaining sleeve', 'shaft', 'magnet 3', 'copper', 'stator iron', 'rotor iron', 'zzz'].map((n) => M.partColour(n));
  g.edgeCount = M.buildEdgeGeometry(b.geometry).getAttribute('position').count;
  return g;
}
