/**
 * The "3D" tab — look at what `simulation/static3d` built.
 *
 * Geometry | Mesh | Simulation.  The first two draw the solver's own section and
 * mesh here; Simulation (Run3DPage) starts the 3-D runs and shows their fields.
 * Every control that changes what is TRUE about the picture (which sector, which
 * half, how much of the mesh survived the cap) states its answer on the status
 * line; the reasoning lives in a HelpTip, never in a paragraph.
 *
 * The one rule this panel exists to enforce: the model is HALF A MACHINE — one
 * anti-periodic sector of the z >= 0 half — and nothing on screen is allowed to
 * suggest otherwise.  The sector banner is not dismissible, and the mirror and
 * repeat toggles are labelled as VIEWING transforms.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Alert, Box, Chip, CircularProgress, FormControlLabel,
  MenuItem, Select, Slider, Switch, Typography,
} from '@mui/material';
import { oneOf } from '../../lib/viewMemory';
import { useRememberedView } from '../../lib/useRememberedView';
import HelpTip from '../common/HelpTip';
import SubTabs, { type SubTabItem } from '../common/SubTabs';
import { HeaderTabs } from '../common/PanelHeader';
import GeometryWarningBanner from '../viewer3d/GeometryWarningBanner';
import Static3DView from './Static3DView';
import Run3DPage from './Run3DPage';
import { fetchGeometry, fetchMachine, fetchMesh, Static3DError } from './api';
import type { GeometryPayload, MachinePayload, SurfacePayload } from './api';

type Panel = 'geometry' | 'mesh' | 'fields';
const PANELS = ['geometry', 'mesh', 'fields'] as const;

// 'live' = the machine currently loaded in the app (backend snapshots the
// active config per request); a preset name from motor_presets.json pins a
// specific frozen design instead.
const PRESET = 'live';
const FIDELITIES = ['coarse', 'medium', 'passport'] as const;

const lbl = { fontSize: 11, color: 'var(--text-3)', whiteSpace: 'nowrap' } as const;
const val = { fontSize: 11, color: 'var(--text-1)', fontWeight: 700 } as const;

/** A number the user is meant to read, not admire. */
const Stat: React.FC<{ k: string; v: React.ReactNode; tip?: React.ReactNode }> = ({ k, v, tip }) => (
  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
    <Typography sx={lbl}>{k}</Typography>
    <Typography sx={val}>{v}</Typography>
    {tip && <HelpTip title={tip} />}
  </Box>
);

const Static3DPanel: React.FC = () => {
  const [panel, setPanel] = useRememberedView<Panel>('static3d.panel', 'geometry', oneOf(PANELS));
  const { t } = useTranslation('field3d');
  const items: SubTabItem<Panel>[] = PANELS.map((id) => ({ id, label: t(`tab.${id}`) }));
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <HeaderTabs tab="static3d">
        <SubTabs value={panel} items={items} onChange={setPanel} ariaLabel={t('tab.label')} testId="static3d-tabs" />
      </HeaderTabs>
      {panel === 'fields' ? <Run3DPage /> : <ModelView panel={panel} />}
    </Box>
  );
};

/** What the solver was given: its section and its mesh. */
const ModelView: React.FC<{ panel: 'geometry' | 'mesh' }> = ({ panel }) => {
  const [fidelity, setFidelity] = useState<string>('coarse');

  const [cutZ, setCutZ] = useState<number | null>(null);
  const [cutTheta, setCutTheta] = useState<number | null>(null);
  const [showAir, setShowAir] = useState(false);
  const [wireframe, setWireframe] = useState(true);
  const [fullRing, setFullRing] = useState(false);
  const [mirrorZ, setMirrorZ] = useState(false);
  const [modelledHalfOnly, setModelledHalfOnly] = useState(false);
  const [showCoils, setShowCoils] = useState(true);
  const [showEndTurns, setShowEndTurns] = useState(false);
  const [showArrows, setShowArrows] = useState(true);
  const [showGrid, setShowGrid] = useState(false);

  const [machine, setMachine] = useState<MachinePayload | null>(null);
  const [geom, setGeom] = useState<GeometryPayload | null>(null);
  const [surface, setSurface] = useState<SurfacePayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  const MATERIALS = 'stage_a';

  // ---- loads -------------------------------------------------------------
  useEffect(() => {
    let dead = false;
    fetchMachine(PRESET, MATERIALS)
      .then((m) => { if (!dead) setMachine(m); })
      .catch((e) => { if (!dead) setErr(e); });
    return () => { dead = true; };
  }, []);

  // Dragging a cut slider fires a request per step, and they do NOT come back in
  // order.  Without this guard the panel settles on whichever response happened
  // to land last — which is how the status line ends up reporting 12 828 faces
  // for a cut that has 7 788.  A number beside a picture that describes a
  // DIFFERENT picture is the exact failure this tab exists to avoid.
  const seq = useRef(0);
  const begin = () => { setBusy(true); setErr(null); return ++seq.current; };
  const current = (n: number) => n === seq.current;

  const loadGeometry = useCallback(() => {
    const n = begin();
    fetchGeometry(PRESET, MATERIALS)
      .then((d) => { if (current(n)) setGeom(d); })
      .catch((e) => { if (current(n)) setErr(e); })
      .finally(() => { if (current(n)) setBusy(false); });
  }, []);

  const loadMesh = useCallback(() => {
    const n = begin();
    fetchMesh(PRESET, MATERIALS, fidelity, { z: cutZ, theta: cutTheta }, showAir, 35000)
      .then((d) => { if (current(n)) setSurface(d); })
      .catch((e) => { if (current(n)) setErr(e); })
      .finally(() => { if (current(n)) setBusy(false); });
  }, [fidelity, cutZ, cutTheta, showAir]);

  useEffect(() => {
    if (panel === 'geometry' && !geom) loadGeometry();
    if (panel === 'mesh') loadMesh();
    // The conductors travel beside the mesh: the geometry is needed here even when the Geometry panel was never opened.  Not through `begin()`: that
    // would make the mesh's own answer look stale.
    if (panel !== 'geometry' && !geom) fetchGeometry(PRESET, MATERIALS).then(setGeom).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panel, fidelity, cutZ, cutTheta, showAir]);

  // ---- derived -----------------------------------------------------------
  const sector = machine?.machine ?? surface?.sector ?? geom?.machine ?? null;
  const sectorDeg = sector?.sector_deg ?? 180;
  const nSectors = sector?.n_sectors ?? 2;
  const radius = (sector?.stator_od_mm ?? 40) / 2;
  const stackHalf = (sector?.stack_mm ?? 12) / 2;
  // What the cut slider is allowed to reach: the modelled half-stack plus the
  // end-turn band — i.e. the part of z that HAS a machine in it.
  const cutZMax = Math.max(1, Math.round(10 * (stackHalf + (geom?.coils.end_turn_band_mm ?? 0))) / 10);

  const shown: SurfacePayload | null = panel === 'mesh' ? surface : null;

  const counts = shown?.counts;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0, gap: 0.75, p: 1 }}>

      {/* ── the one thing that must never scroll off; nothing is said of a motor that is not there */}
      {sector && <Box sx={{
        display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap',
        px: 1, py: 0.5, borderRadius: 1, bgcolor: 'rgba(59,130,246,0.10)',
        border: '1px solid #1d4ed8',
      }}>
        <Typography sx={{ fontSize: 11.5, fontWeight: 700, color: '#93c5fd' }}>
          {sectorDeg}° sector, {sector.antiperiodic ? 'anti-periodic' : 'periodic'} — the machine is {nSectors}× this
          {panel !== 'geometry' || modelledHalfOnly ? `, and z ≥ 0 only (mirror plane at z = 0)` : ''}
        </Typography>
        <HelpTip title={`12 slots / 14 poles repeats every ${sectorDeg}°, and that half holds an odd number of poles, so a ${sectorDeg}° rotation maps the machine onto itself with every magnet reversed. The solver models one sector of the z ≥ 0 half; "repeat" and "mirror" below are viewing transforms of that one solved body, not extra physics.`} />
        {machine?.passport?.match?.matches === false && (
          <Chip size="small" color="warning" label="passport is for a different geometry"
            sx={{ height: 18, fontSize: 10 }} />
        )}
      </Box>}

      {/* ── selector row ─────────────────────────────────────────────────── */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        {panel !== 'geometry' && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
            <Typography sx={lbl}>mesh</Typography>
            <Select size="small" value={fidelity} onChange={(e) => setFidelity(String(e.target.value))}
>
              {FIDELITIES.map((f) => (
                <MenuItem key={f} value={f} sx={{ fontSize: 11 }}>{f}</MenuItem>
              ))}
            </Select>
            <HelpTip title={machine ? Object.entries(machine.fidelities).map(([k, v]) => `${k}: h_gap ${v.h_gap} mm, h_solid ${v.h_solid} mm, P${v.order}, ${v.n_stack}+${v.n_cap} axial layers — ${v.note}`).join(' · ') : 'mesh size and element order'} />
          </Box>
        )}

        <Box sx={{ flex: 1 }} />

        <FormControlLabel sx={{ m: 0 }} control={
          <Switch size="small" checked={fullRing} onChange={(e) => setFullRing(e.target.checked)} />
        } label={<Typography sx={lbl}>repeat ×{nSectors}</Typography>} />
        <FormControlLabel sx={{ m: 0 }} control={
          <Switch size="small" checked={mirrorZ} onChange={(e) => setMirrorZ(e.target.checked)} />
        } label={<Typography sx={lbl}>mirror z</Typography>} />
        <HelpTip title="Viewing transforms of the ONE solved sector — the copies carry no information the solve did not have. |B| is identical in every copy by anti-periodicity and by the z = 0 mirror plane, which is why a magnitude may be mirrored; no signed component is drawn." />
      </Box>

      {/* ── cut planes and view switches ─────────────────────────────────── */}
      {panel !== 'geometry' ? (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 210 }}>
            <Typography sx={lbl}>cut z</Typography>
            {/* Range is the MACHINE, not the box.  It used to run to z_box
                (40 mm on this motor) while the modelled half-stack ends at
                6 mm and the end-turn band at 8.8 — so five sixths of the
                travel cut nothing but far-field air, and the slider read as
                broken ("cut z doesn't work" at 27.5 mm, which is 4.5 stack
                halves above the iron).  Full-box travel is not useful: there
                is nothing out there to cut. */}
            <Slider size="small" min={0} max={cutZMax} step={0.1}
              value={cutZ ?? cutZMax}
              onChange={(_, v) => setCutZ(Number(v) >= cutZMax ? null : Number(v))}
              sx={{ width: 110 }} />
            <Typography sx={val}>{cutZ === null ? 'off' : `${cutZ} mm`}</Typography>
            <HelpTip title={`Keeps only the tets whose centroid sits below this z. The model spans 0 (mirror plane) to ${cutZMax.toFixed(1)} mm — the half stack plus the end-turn band — so that is the whole travel; above it there is only air. Full right = off.`} />
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 210 }}>
            <Typography sx={lbl}>cut θ</Typography>
            <Slider size="small" min={0} max={sectorDeg} step={5}
              value={cutTheta ?? sectorDeg}
              onChange={(_, v) => setCutTheta(Number(v) >= sectorDeg ? null : Number(v))}
              sx={{ width: 110 }} />
            <Typography sx={val}>{cutTheta === null ? 'off' : `${cutTheta}°`}</Typography>
          </Box>
          <HelpTip title="A cut drops whole tets whose centroid is on the far side, so the exposed face is jagged by exactly one element — nothing is re-meshed or interpolated to make it flat." />
          {panel === 'mesh' && (
            <>
              <FormControlLabel sx={{ m: 0 }} control={
                <Switch size="small" checked={wireframe} onChange={(e) => setWireframe(e.target.checked)} />
              } label={<Typography sx={lbl}>edges</Typography>} />
              <HelpTip title="Draws the triangle EDGES of the surface being shown — the mesh lines themselves, so you can see element size and shape rather than infer it from the shading. It is the drawn surface only (the boundary faces of the tets), not the interior of the volume mesh. With air on it also outlines the air elements, which is what turns the picture into a web of lines." />
              <FormControlLabel sx={{ m: 0 }} control={
                <Switch size="small" checked={showAir} onChange={(e) => setShowAir(e.target.checked)} />
              } label={<Typography sx={lbl}>air</Typography>} />
              <HelpTip title="Air is off by default: the mesh is ~69 % air by element count and drawn whole it buries the machine. Switched on, only the air within 1.2 × the stator radius is drawn — the gap and the end region, not the far field." />
            </>
          )}
        </Box>
      ) : (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
          <FormControlLabel sx={{ m: 0 }} control={
            <Switch size="small" checked={showCoils} onChange={(e) => setShowCoils(e.target.checked)} />
          } label={<Typography sx={lbl}>conductors</Typography>} />
          <FormControlLabel sx={{ m: 0 }} control={
            <Switch size="small" checked={showEndTurns} onChange={(e) => setShowEndTurns(e.target.checked)} />
          } label={<Typography sx={lbl}>end-turn band{geom ? ` (${geom.coils.end_turn_band_mm.toFixed(1)} mm)` : ''}</Typography>} />
          <HelpTip title="The winding is modelled as a source field T, not as a swept solid: what is real is the copper cross-section and the axial BAND the end turns occupy (h_ew = tooth_width/2 + wire_width/2 — the same length the 2D copper-loss model has always charged for). A bent-wire bundle would be an illustration, not the model." />
          <FormControlLabel sx={{ m: 0 }} control={
            <Switch size="small" checked={showArrows} onChange={(e) => setShowArrows(e.target.checked)} />
          } label={<Typography sx={lbl}>magnetisation</Typography>} />
          <HelpTip title="Spoke PM: M is TANGENTIAL and alternates pole to pole. Each arrow is that magnet's own M vector as fem_solver_2d.build_materials set it." />
          <FormControlLabel sx={{ m: 0 }} control={
            <Switch size="small" checked={modelledHalfOnly} onChange={(e) => setModelledHalfOnly(e.target.checked)} />
          } label={<Typography sx={lbl}>modelled half only</Typography>} />
          <FormControlLabel sx={{ m: 0 }} control={
            <Switch size="small" checked={showGrid} onChange={(e) => setShowGrid(e.target.checked)} />
          } label={<Typography sx={lbl}>grid</Typography>} />
        </Box>
      )}

      {err != null && (err instanceof Static3DError && err.warnings.length
        ? <GeometryWarningBanner warnings={err.warnings} refused />
        : <Alert severity="error" sx={{ fontSize: 11, py: 0, whiteSpace: 'pre-line' }}>{err instanceof Error ? err.message : String(err)}</Alert>)}

      {/* ── the canvas ───────────────────────────────────────────────────── */}
      <Box sx={{ position: 'relative', flex: 1, minHeight: 320, border: '1px solid var(--line)', borderRadius: 1, overflow: 'hidden' }}>
        {/* The winding travels into EVERY view now.  It used to be dropped
            outside the geometry panel, so the mesh and the field showed a
            machine with no copper in it — when the answer is that the copper
            is real but NOT MESHED: the scalar-potential model carries the
            current as a source field (curl T = J), so there is no conductor
            region to colour.  Drawn translucent beside a field map, and the
            note under the view says so. */}
        <Static3DView
          sourceKey={`static3d:${panel}:${radius}`}
          geom={geom}
          surface={shown}
          scale={null}
          vectors={null}
          wireframe={panel === 'mesh' && wireframe}
          showCoils={showCoils}
          showEndTurns={showEndTurns}
          showMagnetArrows={showArrows}
          fullRing={fullRing}
          mirrorZ={mirrorZ}
          modelledHalfOnly={modelledHalfOnly}
          sectorDeg={sectorDeg}
          nSectors={nSectors}
          antiperiodic={sector?.antiperiodic ?? true}
          radiusMm={radius}
          showGrid={showGrid}
        />
        {busy && (
          <Box sx={{
            position: 'absolute', inset: 0, display: 'flex', alignItems: 'center',
            justifyContent: 'center', gap: 1, bgcolor: 'rgba(6,13,23,0.65)', zIndex: 5,
          }}>
            <CircularProgress size={26} />
            <Typography sx={{ fontSize: 11.5, color: 'var(--text-2)' }}>
              {panel === 'mesh' ? 'building the tet mesh (gmsh) — first time only' : 'loading'}
            </Typography>
          </Box>
        )}
      </Box>

      {/* ── the status line: what is on screen, in numbers ───────────────── */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap', px: 0.5 }}>
        {sector && (
          <Stat k="machine" v={`${sector.num_slots}s/${sector.num_poles}p · OD ${sector.stator_od_mm.toFixed(1)} · stack ${sector.stack_mm} mm`}
            tip={`gap ${sector.air_gap_mm.toFixed(2)} mm, Br ${sector.Br_T} T, magnet ${sector.materials?.magnet ?? '?'} — ${machine?.materials_note ?? ''}`} />
        )}
        {panel === 'geometry' && geom && (
          <Stat k="bodies" v={`${geom.regions.length} regions · ${geom.coils.n_sides_sector} of ${geom.coils.n_sides_full_ring} conductors`}
            tip={`the CAD cross-section clipped to the sector — the same polygons the 2D solver meshes. ${geom.coils.note}`} />
        )}
        {/* Why the copper carries no mesh lines, said where the question gets
            asked instead of left to be discovered by looking. */}
        {panel !== 'geometry' && geom && showCoils && (
          <Stat k="copper" v={`${geom.coils.n_sides_sector} conductors · not meshed`}
            tip={"There are ZERO copper elements in this model — the mesh is stator, rotor, shaft, magnets and air. A total-scalar-potential formulation cannot carry a current as a conducting region: the winding enters as a SOURCE FIELD T with curl T = J (simulation/static3d/winding3d.py), assembled as the integral of T · curl v. So the copper you see is the CAD solid, drawn for position and scale, and it has no mesh to show. It is translucent beside a field map for the same reason: nothing was solved inside it."} />
        )}
        {counts && (
          <>
            <Stat k="volume mesh" v={`${counts.tets.toLocaleString()} tets · ${counts.nodes.toLocaleString()} nodes`}
              tip={`${counts.tets_solid.toLocaleString()} solid, ${counts.tets_air.toLocaleString()} air. Cross-section ${counts.n_tri_2d} triangles × ${counts.axial_layers} axial layers. This is the MODEL; the picture is its surface.`} />
            <Stat k="drawn" v={`${shown!.faces_shown.toLocaleString()} of ${shown!.faces_total.toLocaleString()} surface faces`}
              tip="surface = material interfaces and the cut planes. Interior faces between two tets of the same region are never shipped." />
            {shown!.decimated && (
              <Chip size="small" color="warning" sx={{ height: 18, fontSize: 10 }}
                label={`decimated to ${shown!.max_tris.toLocaleString()}`} />
            )}
          </>
        )}
      </Box>
    </Box>
  );
};

export default Static3DPanel;
