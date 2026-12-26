// One display system for motors: the points-limited decision, the unified open, the stored thermal / mechanical tiles,
// the Motors-tab project highlight and the read-only map helpers (synthetic data only).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  configureShow, dutyToOpen, fieldKindFromName, isNotComputed, mechStaleReasons, frictionMarks, mechTiles, thermalSource, worstCaseLabel, partSafetyFactors, pickPointDuty, pointDuties, provenanceLine, retentionVerdict,
  storedFieldKinds, thermalTiles, limitKind, ownRotorStress, pointBlocks, pointMechanical, pointThermal, plausibleC, sameRpm, shortTimeMapWords,
} from '../pointsLimited.ts';
import { highlightIndex, isConfigHighlighted, isDieHighlighted, motorKey, pickFocusProject } from '../projectFocus.ts';
import { outlineLoops, parametersLine, partBoundaryEdges, segmentSet, weldVertices } from '../storedFieldPayload.ts';

const duty = (name, extra = {}) => ({ duty: name, has_result: true, operating_point: {}, comparison: {}, ...extra });
const view = (mode, duties, extra = {}) => ({ die: 'D', config: 'c1', configure_available: mode === 'full', configure_duties: [], mode, duties, ...extra });

// ── the mode decision ────────────────────────────────────────────────────────

test('points-limited only on a clear "points" answer without a passport; everything else keeps the full Configure', () => {
  assert.equal(configureShow(view('points', [duty('a')])), 'points-limited');
  assert.equal(configureShow(view('full', [duty('a')])), 'full');
  assert.equal(configureShow(view('empty', [])), 'full');
  assert.equal(configureShow(null), 'full');
  assert.equal(configureShow(undefined), 'full');
  // a passport that exists wins even if the server said points (never replace the full path on a contradiction)
  assert.equal(configureShow({ ...view('points', [duty('a')]), configure_available: true }), 'full');
});

test('the mode switch stands on the loaded duty when it has a point, keeps the user choice, else the first point', () => {
  const v = view('points', [duty('rated'), duty('peak'), { duty: 'none', has_result: false }]);
  assert.deepEqual(pointDuties(v).map((d) => d.duty), ['rated', 'peak']);
  assert.equal(pickPointDuty(v, 'peak'), 'peak');
  assert.equal(pickPointDuty(v, 'none'), 'rated');            // the loaded duty has no point
  assert.equal(pickPointDuty(v, 'peak', 'rated'), 'rated');   // the user's own switch wins while it is valid
  assert.equal(pickPointDuty(v, 'peak', 'gone'), 'peak');
  assert.equal(pickPointDuty(view('points', []), 'x'), null);
  assert.equal(pickPointDuty(null, 'x'), null);
});

// ── the unified open ─────────────────────────────────────────────────────────

test('a project motor click loads a duty exactly like the Motors tab would: asked, passport duty, first result, default, first duty', () => {
  assert.equal(dutyToOpen({ configure_duty: 'cd', default_duty: 'dd', duties: ['x'], results: [] }, 'asked'), 'asked');
  assert.equal(dutyToOpen({ configure_duty: 'cd', default_duty: 'dd', duties: ['x'], results: [] }), 'cd');
  assert.equal(dutyToOpen({ configure_duty: null, default_duty: 'dd', duties: ['x'], results: [{ duty: 'r1', has_result: false }, { duty: 'r2', has_result: true }] }), 'r2');
  assert.equal(dutyToOpen({ configure_duty: null, default_duty: 'dd', duties: ['x'], results: [] }), 'dd');
  assert.equal(dutyToOpen({ configure_duty: null, default_duty: null, duties: [{ name: 'first' }, 'second'], results: [] }), 'first');
  assert.equal(dutyToOpen({ configure_duty: null, default_duty: null, duties: [], results: [] }), null);
  assert.equal(dutyToOpen({ configure_duty: ' ', default_duty: '', duties: undefined, results: undefined }), null);
});

// ── thermal / mechanical tiles + provenance ──────────────────────────────────

test('thermal tiles: the bearing seat, S1 and S2 only - winding / magnet / housing are the information panel', () => {
  const t = {
    duty_temps: { kind: 'coupled', winding_c: 128.5, magnet_c: 70, housing_c: 64, bearing_c: 55, provenance: { computed_at: '2026-10-25T10:00:00' } },
    s1: { I_cont_A_rms: 41.5, limiting_part: 'winding' },
    s2: { time_to_limit_s: 160, limiting_part: 'winding' },
  };
  const byId = Object.fromEntries(thermalTiles(t).map((x) => [x.id, x.value]));
  assert.deepEqual(byId, { bearing: 55, s1: 41.5, s2: 160 });
  assert.deepEqual(thermalSource(t), { kind: 'coupled', day: '2026-10-25 10:00' });
  const noHousing = Object.fromEntries(thermalTiles({ duty_temps: { kind: 'thermal', winding_c: 120 } }).map((x) => [x.id, x.value]));
  assert.deepEqual(noHousing, {});                                       // a missing value is not drawn (owner 2026-10-26), never 0
  assert.deepEqual(thermalTiles(null), []);
});

test('a limit-search state yields no temperature tile - it is its own line', () => {
  const t = { limit_search: { kind: 'coupled', winding_c: 179.6 }, s1: { I_cont_A_rms: 30 } };
  assert.deepEqual(thermalTiles(t).map((x) => x.id), ['s1']);
  assert.equal(thermalSource(t), null);
});

test('mechanical tiles, retention verdict and the safety factors per part (smallest first)', () => {
  const m = { rotor_stress: {
    sf_min: 3.4, max_displacement_um: 12.5, proof_rpm: 23000, rotor_od_growth_um: 9.1,
    retention: { status: 'pass' },
    parts: { rotor_core: { safety_factor: 5.2, material: 'steel' }, sleeve: { safety_factor: 3.4, material: 'GFRP' }, magnet: {} },
  } };
  const byId = Object.fromEntries(mechTiles(m).map((x) => [x.id, x.value]));
  assert.deepEqual(byId, { sfMin: 3.4, displacement: 12.5, proofRpm: 23000, odGrowth: 9.1 });
  assert.equal(retentionVerdict(m), 'pass');
  assert.equal(retentionVerdict({ rotor_stress: { retention: { status: 'fail' } } }), 'fail');
  assert.equal(retentionVerdict({ rotor_stress: { retention: { message: 'x' } } }), 'unknown');
  assert.equal(retentionVerdict(null), 'unknown');
  assert.deepEqual(partSafetyFactors(m).map((p) => p.part), ['sleeve', 'rotor_core']);   // the part with no SF is not listed
  assert.deepEqual(mechTiles(null), []);
  assert.deepEqual(mechTiles({ modes: {} }), []);
});

test('a record solved without friction is marked, one that settled is not', () => {
  assert.deepEqual(frictionMarks({ rotor_stress: { sf_min: 2 } }), []);
  assert.deepEqual(frictionMarks(null), []);
  assert.deepEqual(frictionMarks({ rotor_stress: { sf_min: 2, without_friction: true, limit_speed_without_friction: [3, 6] } }),
    [{ id: 'factors' }, { id: 'limit', n: 3, total: 6 }]);
  for (const lng of ['en', 'zh-CN']) {
    const w = JSON.parse(readFileSync(new URL(`../../../locales/${lng}/development.json`, import.meta.url), 'utf8')).points.mech.friction;
    assert.ok(w.factors && w.factorsTip && w.limit && w.limitTip);
  }
});

test('provenance line names the date, the solver and the mesh; missing parts are left out', () => {
  assert.equal(provenanceLine({ computed_at: '2026-10-26T09:15:30', code_version: 'abcdef0123456789', app_version: '0.1.9', mesh_size_mm: 1.5, n_triangles: 12000 }),
    '2026-10-26 09:15 · abcdef01 v0.1.9 · 1.5 mm, 12,000 tri');
  assert.equal(provenanceLine({ recorded_at: '2026-10-26T09:15:30' }), '2026-10-26 09:15');
  assert.equal(provenanceLine({}), '');
  assert.equal(provenanceLine(null), '');
});

test('stored field kinds follow the viewer order and only the stored ones', () => {
  assert.deepEqual(storedFieldKinds({ fields: { rotor_stress: {}, em: {} } }), ['em', 'rotor_stress']);
  assert.deepEqual(storedFieldKinds({ fields: {} }), []);
  assert.deepEqual(storedFieldKinds(null), []);
});

// ── the Motors tab highlight ─────────────────────────────────────────────────

test('project highlight: configurations and dies of the selected project, alias or canonical name, case-insensitive', () => {
  const idx = highlightIndex([{ die: 'Alias', canonical_die: 'Canon by x', config: 'opt1' }, { die: 'Other', config: 'A' }]);
  assert.equal(isConfigHighlighted(idx, 'alias', 'OPT1'), true);
  assert.equal(isConfigHighlighted(idx, 'Canon by x', 'opt1'), true);
  assert.equal(isConfigHighlighted(idx, 'Alias', 'opt2'), false);             // same die, another configuration
  assert.equal(isDieHighlighted(idx, 'ALIAS'), true);
  assert.equal(isDieHighlighted(idx, 'Third'), false);
  assert.equal(motorKey(' D ', 'C'), motorKey('d', 'c'));
  const empty = highlightIndex(null);
  assert.equal(isDieHighlighted(empty, 'Alias'), false);
});

test('another project highlights its own motors; a project the caller no longer sees is not trusted', () => {
  const projects = [{ id: 'p1', title: 'One' }, { id: 'p2', title: 'Two' }];
  assert.deepEqual(pickFocusProject(projects, { id: 'p2', title: null }), { id: 'p2', title: 'Two' });
  assert.equal(pickFocusProject(projects, { id: 'gone', title: 'Old' }), null);
  assert.equal(pickFocusProject(projects, null), null);
  const a = highlightIndex([{ die: 'D1', config: 'c' }]);
  const b = highlightIndex([{ die: 'D2', config: 'c' }]);
  assert.equal(isDieHighlighted(a, 'D1'), true);  assert.equal(isDieHighlighted(a, 'D2'), false);
  assert.equal(isDieHighlighted(b, 'D2'), true);  assert.equal(isDieHighlighted(b, 'D1'), false);
});

test('wiring: the Motors tab has the selector and FamilyCatalog marks rows from the highlight store (no list filtering)', () => {
  const src = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
  assert.match(src('../../../components/catalog/MotorsCatalog.tsx'), /<ProjectHighlightSelect \/>/);
  const fam = src('../../../components/catalog/FamilyCatalog.tsx');
  assert.match(fam, /isConfigHighlighted\(projectIndex, dieName, cfgName\)/);          // the motor row's mark (one catalog)
  assert.match(fam, /isDieHighlighted\(projectIndex, d\.name\)/);
  const sel = src('../../../components/catalog/ProjectHighlightSelect.tsx');
  assert.match(sel, /developmentApi\.motors\(chosen\.id, true\)/);                // through the project route's own gates
  assert.match(src('../../../lib/openProjectMotor.ts'), /useProjectFocusStore\.getState\(\)\.set/);   // opening a motor sets the focus
});

// ── the read-only maps ───────────────────────────────────────────────────────

test('part boundary edges: the mesh border and every edge between two parts, each once', () => {
  // two triangles sharing the diagonal; same part -> only the 4 border edges, different parts -> the diagonal too
  const tris = [[0, 1, 2], [0, 2, 3]];
  assert.equal(partBoundaryEdges(tris, [1, 1], 4).length, 4);
  const split = partBoundaryEdges(tris, [1, 2], 4);
  assert.equal(split.length, 5);
  assert.ok(split.some(([a, b]) => (a === 0 && b === 2) || (a === 2 && b === 0)));
  const loops = outlineLoops([[0, 0], [10, 0], [10, 10], [0, 10]], tris, [1, 2], 2);
  assert.equal(loops.length, 5);
  assert.ok(loops.every((l) => l.length === 2));
  assert.ok(loops.flat().some(([x, y]) => x === 20 && y === 20));               // scaled
});

test('parameters line: operating point, mesh, solver, date - only what is known', () => {
  assert.equal(parametersLine({ rpm: 3000.4, currentA: 41.55, gammaDeg: 12, provenance: 'p' }), '3000 rpm · 41.5 A · 12.0° · p');
  assert.equal(parametersLine({ rpm: null, provenance: 'p' }), 'p');
  assert.equal(parametersLine({}), '');
});

test('wiring: a click on a Development motor row opens it like the Motors tab; the action cell keeps its own buttons', () => {
  const src = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
  const page = src('../components/DevelopmentPage.tsx');
  assert.match(page, /onRowClick=\{\(r\) => \{ if \(!r\.history\) void openProjectMotor\(\{ id: selected\.id, title: selected\.title \}, r\.motor, r\.result\.duty\)/);
  assert.match(page, /renderRowEnd=\{\(r\) => <Box component="td" onClick=\{\(e\) => e\.stopPropagation\(\)\}/);   // buttons do not also trigger the row
  const table = src('../../../components/compare/SharedComparisonTable.tsx');
  assert.match(table, /onClick=\{onRowClick \? \(\) => onRowClick\(row\) : undefined\}/);
});

test('mechanical worst case: label from the record, stale reasons (superseded solver / other geometry)', () => {
  const m = { rotor_stress: { worst_case: { rpm: 23000, torque_nm: 7.5, loads: 'both' }, solver_status: 'superseded', geometry_status: 'differs', stale: true } };
  assert.equal(worstCaseLabel(m), '23,000 rpm, 7.50 N·m');
  assert.deepEqual(mechStaleReasons(m), ['superseded', 'geometry']);
  assert.deepEqual(mechStaleReasons({ rotor_stress: { solver_status: 'current', geometry_status: 'unknown' } }), []);
  assert.deepEqual(mechStaleReasons({ rotor_stress: { solver_status: 'unknown' } }), []);       // undated: not flagged stale, not claimed current either
  assert.equal(worstCaseLabel({ rotor_stress: { worst_case: { rpm: 1000 } } }), '1,000 rpm');
  assert.equal(worstCaseLabel(null), '');
  // the magnetic pull (2026-10-26): its peak and its source ride on the label
  assert.equal(worstCaseLabel({ rotor_stress: { worst_case: { rpm: 23000, torque_nm: 7.5, pull_source: 'em', pull_mpa: 0.734 } } }),
    '23,000 rpm, 7.50 N·m, pull 0.73 MPa (EM field)');
  assert.equal(worstCaseLabel({ rotor_stress: { worst_case: { rpm: 1000, pull_source: 'uniform', pull_mpa: 0.7 } } }),
    '1,000 rpm, pull 0.70 MPa (estimate)');
});

test('field kinds: the tab-style names map to the stored kinds; an unknown kind or a 404 is "not computed", not an error', () => {
  assert.equal(fieldKindFromName('mech'), 'rotor_stress');
  assert.equal(fieldKindFromName('Mechanical'), 'rotor_stress');
  assert.equal(fieldKindFromName('em'), 'em');
  assert.equal(fieldKindFromName('bogus'), null);
  assert.equal(fieldKindFromName(undefined), null);
  assert.equal(isNotComputed({ status: 404, message: 'x' }), true);
  assert.equal(isNotComputed(new Error('Not computed')), true);
  assert.equal(isNotComputed({ status: 400, message: 'Unknown field kind' }), false);
  assert.equal(isNotComputed(null), false);
});

test('wiring: the UI asks only for the stored kind names and shows a 404 as "not computed"', () => {
  const src = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
  const panel = src('../../../components/compare/PointsConfigure.tsx');
  assert.match(panel, /isNotComputed\(e\)/);
  assert.match(panel, /FIELD_KIND_ORDER\.map/);                                   // the toggles are the stored kind names
  assert.deepEqual(['em', 'thermal', 'rotor_stress'], [...src('../pointsLimited.ts').matchAll(/FIELD_KIND_ORDER: readonly FieldKind\[\] = \[([^\]]*)\]/g)][0][1].split(',').map((x) => x.trim().replace(/'/g, '')));
  const results = src('../../../components/compare/StoredPointResults.tsx');
  assert.doesNotMatch(results, /mech-stale-|notComputed|not computed/i);          // a superseded / foreign record is not drawn, and nothing says "not computed"
});

// ── the part outlines are the domain boundaries of the mesh (owner screen 2026-10-26) ────────────────────────────────
// A spoke rotor (hub, iron ring with magnet slabs, sleeve) built twice: as ONE welded mesh and as ONE SECTOR copied n times
// with its own nodes per copy - what the solver hands out.  The client derivation must give the same segment set for both.
const RADII = [10, 20, 24, 28, 32, 34, 36];
const SECTORS = 8, NTH = 12, THETA0 = 0.3;
const domainOf = (rMid, jj) => (rMid < 20 ? 3 : rMid >= 34 ? 2 : (rMid >= 24 && rMid < 32 && jj >= 4 && jj < 8) ? 1 : 0);
function polarGrid(cells, theta0, wrap, copies) {
  const dTh = 2 * Math.PI / SECTORS / NTH, cols = wrap ? cells : cells + 1;
  const verts = [], tris = [], dom = [];
  for (let k = 0; k < copies; k++) {
    const base = verts.length;
    const th0 = theta0 + k * cells * dTh;
    for (let i = 0; i < RADII.length; i++) for (let j = 0; j < cols; j++) verts.push([RADII[i] * Math.cos(th0 + j * dTh), RADII[i] * Math.sin(th0 + j * dTh)]);
    const node = (i, j) => base + i * cols + (wrap ? j % cols : j);
    for (let i = 0; i < RADII.length - 1; i++) for (let j = 0; j < cells; j++) {
      const d = domainOf(0.5 * (RADII[i] + RADII[i + 1]), j % NTH);
      tris.push([node(i, j), node(i, j + 1), node(i + 1, j + 1)], [node(i, j), node(i + 1, j + 1), node(i + 1, j)]);
      dom.push(d, d);
    }
  }
  return { verts, tris, dom };
}

test('the stored viewer draws the domain boundaries: a replicated sector gives the same outline as the whole rotor, no seam, no cut face', () => {
  const full = polarGrid(SECTORS * NTH, THETA0, true, 1);
  const sector = polarGrid(NTH, THETA0, false, SECTORS);       // sector copies: own nodes, the seam nodes duplicated
  // the copies were laid at the sector angles by construction (th0 = theta0 + k * cells * dTh)
  const truth = segmentSet(outlineLoops(full.verts, full.tris, full.dom));
  const got = segmentSet(outlineLoops(sector.verts, sector.tris, sector.dom));
  assert.ok(truth.size > 100);
  assert.deepEqual([...got].sort(), [...truth].sort());
  // the old index-based reading of the same replicated mesh draws the seams (the zigzag): extra, single-sided radial edges
  const naive = partBoundaryEdges(sector.tris, sector.dom, sector.verts.length);
  const radial = naive.filter(([a, b]) => Math.abs(Math.hypot(...sector.verts[a]) - Math.hypot(...sector.verts[b])) > 1);
  const seamEdges = radial.length;
  const welded = outlineLoops(sector.verts, sector.tris, sector.dom).filter(([p, q]) => Math.abs(Math.hypot(...p) - Math.hypot(...q)) > 1).length;
  assert.ok(seamEdges > welded + 2 * SECTORS * 4 - 1, `${seamEdges} index-based radial edges vs ${welded} welded`);
});

test('a split mesh (interface nodes duplicated per part) draws each interface once; welding does not merge distinct points', () => {
  const v = [[0, 0], [1, 0], [1, 1], [0, 1], [1, 0], [2, 0], [2, 1], [1, 1]];
  const t = [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]];
  const seg = segmentSet(outlineLoops(v, t, [0, 0, 1, 1]), 1e-3);
  assert.equal(seg.size, 7);                                  // 6 border edges + the interface once
  const { xy } = weldVertices(v);
  assert.equal(xy.length, 6);
});

test('EM rule: the air side does not make an outline of its own, classes decide (groupOf / draw)', () => {
  const v = [[0, 0], [1, 0], [1, 1], [0, 1]];
  const t = [[0, 1, 2], [0, 2, 3]];
  const cls = (d) => (d >= 10 ? 1 : 0);                       // 0 = air, >0 = a material class
  const opts = { groupOf: cls, draw: (a, b) => a > 0 || (b !== undefined && b > 0) };
  assert.equal(outlineLoops(v, t, [0, 0], 1, opts).length, 0);          // air only: nothing
  assert.equal(outlineLoops(v, t, [10, 11], 1, opts).length, 4);        // two tags of ONE class: border only, no line between them
  assert.equal(outlineLoops(v, t, [0, 10], 1, opts).length, 3);         // air | material: the contact line + the material's own 2 border edges (air borders are not outlines)
});

// ── only real results that belong to the selected point (owner 2026-10-26) ───────────────────────────────────────────

const peak = (extra = {}) => ({ duty: 'peak', has_result: true, operating_point: { rpm: 1000, current_arms: 336 }, ...extra });
const stress = (over = {}) => ({ sf_min: 24.21, max_displacement_um: 8, proof_rpm: 1000, request_rpm: 1000, worst_case: { rpm: 1000, torque_nm: 900 }, solver_status: 'current', geometry_status: 'match', stale: false, ...over });

test('a stress record solved at another speed than the point is not the point\'s mechanical result (850 rpm card under the 1000 rpm point)', () => {
  const foreign = peak({ mechanical: { rotor_stress: stress({ proof_rpm: 850, request_rpm: 850, worst_case: { rpm: 850, torque_nm: 721.65 } }) } });
  assert.equal(ownRotorStress(foreign), null);
  assert.equal(pointMechanical(foreign), null);
  assert.equal(pointBlocks(foreign).mechanical, false);
  const own = peak({ mechanical: { rotor_stress: stress() } });
  assert.equal(ownRotorStress(own).sf_min, 24.21);
  assert.equal(pointBlocks(own).mechanical, true);
  assert.equal(worstCaseLabel(pointMechanical(own)), '1,000 rpm, 900.00 N·m');         // the card states the record's own speed and torque
  // the proof case may run above the point's speed: the speed it was ASKED at is the point's
  assert.equal(ownRotorStress(peak({ mechanical: { rotor_stress: stress({ proof_rpm: 1200, worst_case: { rpm: 1200 } }) } })).sf_min, 24.21);
  assert.ok(sameRpm(1000, 1005) && !sameRpm(1000, 1100));
});

test('a superseded or other-geometry stress record is hidden; with nothing else in the block the block is not drawn', () => {
  for (const bad of [{ solver_status: 'superseded' }, { geometry_status: 'differs' }, { stale: true }]) {
    const d = peak({ mechanical: { rotor_stress: stress(bad) } });
    assert.equal(pointMechanical(d), null, JSON.stringify(bad));
    assert.equal(pointBlocks(d).mechanical, false);
  }
  assert.equal(pointMechanical(peak()), null);                                          // never computed: no block
  assert.equal(pointBlocks(peak()).mechanical, false);
  // ring modes of the duty keep a mechanical block, but without a stress record there are no stress tiles to draw
  const modesOnly = peak({ mechanical: { modes: { frequencies_hz: [100] }, rotor_stress: stress({ solver_status: 'superseded' }) } });
  assert.deepEqual(Object.keys(pointMechanical(modesOnly)), ['modes']);
  assert.equal(pointBlocks(modesOnly).mechanical, false);
});

test('thermal block: drawn only with a real temperature, S1 / S2 value or a labelled limit line; impossible numbers are never shown', () => {
  assert.equal(pointThermal(peak()), null);
  assert.equal(pointBlocks(peak()).thermal, false);
  assert.equal(pointThermal(peak({ thermal: {} })), null);
  assert.equal(pointThermal(peak({ thermal: { duty_temps: { kind: 'coupled' } } })), null);       // no number in it
  const withS2 = peak({ thermal: { s2: { time_to_limit_s: 44, limiting_part: 'winding' } } });
  assert.deepEqual(thermalTiles(withS2.thermal).map((x) => [x.id, x.value]), [['s2', 44]]);
  assert.equal(pointBlocks(withS2).thermal, true);
  // t_min -147.4 degC on the peak record (a translated 'limited' map): nothing impossible reaches a tile or a line
  assert.equal(plausibleC(-147.4), false);
  assert.equal(plausibleC(200), true);
  assert.equal(plausibleC(1800), true);                                                 // an over-limit temperature is shown as it is
  assert.deepEqual(thermalTiles({ duty_temps: { kind: 'thermal', winding_c: -147.4, magnet_c: 90, bearing_c: -300 } }).map((x) => x.id), []);
  assert.equal(pointThermal(peak({ thermal: { duty_temps: { kind: 'thermal', winding_c: -147.4 } } })), null);
  assert.equal(pointThermal(peak({ thermal: { limit_search: { kind: 'coupled_limit', solve_to: 'continuous', winding_c: -147.4 } } })), null);
  assert.notEqual(pointThermal(peak({ thermal: { limit_search: { kind: 'coupled_limit', solve_to: 'continuous', winding_c: 200 } } })), null);
});

test('a limit line says what the record is: S1 continuous limit, time-to-limit run, or a plain search', () => {
  assert.equal(limitKind({ kind: 'coupled_limit', solve_to: 'continuous' }), 'continuous');
  assert.equal(limitKind({ kind: 'coupled_limit', solve_to: 'limits', mode: 'limited' }), 'time');
  assert.equal(limitKind({ kind: 'coupled' }), 'search');
  assert.equal(limitKind(null), 'search');
});

test('map kinds: a map stamped with another speed, an impossible temperature range, or a foreign stress map is not offered', () => {
  const d = peak({ fields: {
    em: { point: { rpm: 1000 } }, thermal: { point: { rpm: 1000, T_min: -147.4, T_max: 200 } }, rotor_stress: { point: { rpm: 850 } },
  } });
  assert.deepEqual(storedFieldKinds(d), ['em']);
  assert.deepEqual(storedFieldKinds(peak({ fields: { thermal: { point: { rpm: 1000, T_min: 25, T_max: 120 } }, em: { point: { rpm: 850 } } } })), ['thermal']);
  // the stress map is the point's when the point's own stress record is
  assert.deepEqual(storedFieldKinds(peak({ mechanical: { rotor_stress: stress() }, fields: { rotor_stress: { point: { rpm: 1200 } } } })), ['rotor_stress']);
  assert.equal(pointBlocks(d).fields, true);
  assert.equal(pointBlocks(peak({ fields: { em: { point: { rpm: 850 } } } })).fields, false);
});

test('wiring: blocks without real results are not drawn at all - no header, no empty tiles, no "not computed" line', () => {
  const src = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
  const results = src('../../../components/compare/StoredPointResults.tsx');
  assert.match(results, /if \(!blocks\.thermal && !blocks\.mechanical\) return null;/);
  assert.match(results, /\{blocks\.thermal && <Box/);
  assert.match(results, /\{blocks\.mechanical && <Box/);
  const panel = src('../../../components/compare/PointsConfigure.tsx');
  assert.match(panel, /const showTiles = useMemo\(\(\) => panelRows\(panel\)\.length > 0, \[panel\]\);/);   // the shared panel's own rows, temperatures included
  assert.match(panel, /\{showTiles && panel && <Box/);
  assert.match(panel, /\{!focus && kinds\.length > 0 && <Box/);                                       // the maps panel only when a map belongs to the point
  assert.doesNotMatch(panel, /field\?\.missing && <Typography|kinds\.length === 0 &&/);
});

test('the temperature map of a short-time duty says which state it shows and how long the duty runs, in every language', () => {
  const steady = { state: 'steady', part: 'magnet', limit_c: 180, time_s: 1333.7, start_c: 40 };
  const text = (lng, m) => {
    const doc = JSON.parse(readFileSync(new URL(`../../../locales/${lng}/development.json`, import.meta.url), 'utf8'));
    const say = (key, values) => key.split('.').reduce((o, k) => o[k], doc).replace(/\{(\w+)\}/g, (_, k) => values[k]);
    const w = shortTimeMapWords(m);
    return say(w.key, { ...w.values, part: say(w.part, {}) });
  };
  assert.equal(text('en', steady),
    'Steady temperatures if this load never stopped. This duty is short-time: from cold (40 °C) the hottest magnet reaches its 180 °C limit after 22 min 14 s.');
  assert.equal(text('en', { ...steady, state: 'limited', part: 'winding', limit_c: 200, time_s: 50 }),
    'Temperatures at the moment the winding reaches its 200 °C limit: 50 s after a start from cold (40 °C). This duty is short-time.');
  assert.equal(text('zh-CN', { ...steady, part: 'winding', limit_c: 200, time_s: 50 }),
    '假设此负载一直持续时的稳态温度。该工况为短时工况：从冷态（40 °C）起，绕组经 50 s 达到 200 °C 限值。');
  for (const lng of ['en', 'zh-CN']) {
    for (const state of ['steady', 'limited']) {
      for (const part of ['winding', 'magnet', 'bearing', 'housing', 'magnet_br', 'another', null]) {
        for (const limit_c of [150, null]) {
          const said = text(lng, { ...steady, state, part, limit_c });
          assert.ok(said.includes('22 min 14 s') && !/[{}]|undefined|null|NaN/.test(said), said);
          if (limit_c === null) assert.ok(!said.includes('0 °C limit') && !said.includes('0 °C 限值'), said);
        }
      }
    }
  }
  // no time or no start temperature on the record: nothing is said, never guessed
  for (const m of [undefined, null, { ...steady, time_s: null }, { ...steady, start_c: undefined }]) assert.equal(shortTimeMapWords(m), null);
});

test('the sentence stands in the one viewer every page draws a stored map with', () => {
  const viewer = readFileSync(new URL('../../../components/compare/StoredFieldViewer.tsx', import.meta.url), 'utf8');
  assert.match(viewer, /shortTimeMapWords\(field\.short_time_map\)/);
  assert.match(viewer, /data-testid="stored-field-short-time" sx=\{\{ fontSize: 13/);
});
