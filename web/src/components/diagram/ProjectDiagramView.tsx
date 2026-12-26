/** A project's diagram, filling the box it stands in (the tab Schemas, a page, or ProjectDiagramDialog): blocks and frames, wires in layers, the details of what is clicked,
 *  and editing for those who may change the project's documents.  `save` stores it (docs/PROJECT_DIAGRAM.md). */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent, MutableRefObject, ReactNode } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, FormControlLabel, IconButton, Link, ListSubheader, Menu, MenuItem, Stack, Switch, TextField, Tooltip, Typography } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import AddIcon from '@mui/icons-material/Add';
import AccountTreeOutlinedIcon from '@mui/icons-material/AccountTreeOutlined';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import FileDownloadOutlinedIcon from '@mui/icons-material/FileDownloadOutlined';
import UndoIcon from '@mui/icons-material/Undo';
import UnfoldLessIcon from '@mui/icons-material/UnfoldLess';
import { Background, BaseEdge, ConnectionMode, Controls, EdgeLabelRenderer, Handle, MarkerType, Position, ReactFlow } from '@xyflow/react';
import type { Connection, Edge, EdgeProps, Node, NodeChange, NodeProps, ReactFlowInstance } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { adopt, arrange, closable, closeGroups, inside, moveRow, settle, withPorts } from './diagramLayout';
import { DASH, diagramSvg, INK, INK_2, LINE, STATUS_COLOR, WARN } from './diagramSvg';
import { diagramWords, worded } from './diagramWords';
import type { DiagramWords } from './diagramWords';
import { KIND_ICON, KINDS } from './kindIcons';
import { freshId, paramsToText, parseDiagram, SLOTS, textToParams, traceNode, wireLabel, withoutNode } from './projectDiagram';
import type { DiagramEdge, DiagramFact, DiagramGroup, DiagramNode, DiagramStatus, ProjectDiagram } from './projectDiagram';
import { routePath, routeWires } from './routeWires';
import type { WireRoute } from './routeWires';

const STATUSES: DiagramStatus[] = ['decided', 'open', 'gap'];
const SIDES = [['l', Position.Left], ['r', Position.Right], ['t', Position.Top], ['b', Position.Bottom]] as const;
const FRAME = 'group:', TITLE_BAR = 'diagram-frame-title', UNDO_STEPS = 100;

/** a box somebody drew, with a status of its own; a part of the project and a standard block are described by their specification */
const isPlain = (n: DiagramNode): boolean => !n.part && !n.role && !n.frame;

const Ports = ({ editing }: { editing: boolean }) => <>{SIDES.map(([side, position]) => Array.from({ length: SLOTS }, (_, i) => <Handle key={`${side}${i + 1}`} id={`${side}${i + 1}`} type="source" position={position}
  isConnectable={editing} style={{ [side === 'l' || side === 'r' ? 'top' : 'left']: `${((i + 1) * 100) / (SLOTS + 1)}%`, width: 7, height: 7, background: '#64748b', opacity: editing ? 1 : 0 }} />))}</>;

type BlockData = { block: DiagramNode; dim: boolean; editing: boolean; words: DiagramWords };
type FrameData = { frame: DiagramGroup; editing: boolean; picked: boolean; close?: () => void; closeLabel: string };

const Block = memo(function Block({ data, selected }: NodeProps<Node<BlockData>>) {
  const { block, dim, editing, words } = data;
  const plain = isPlain(block), gap = plain && block.status === 'gap', icon = block.kind ? KIND_ICON[block.kind] : undefined;
  return <Box data-testid={`diagram-block-${block.id}`} sx={{ width: block.w, height: block.h, boxSizing: 'border-box', px: 1, py: 0.5, bgcolor: '#fff', color: INK, borderRadius: 1,
    border: `2px ${gap ? 'dashed' : 'solid'} ${selected ? '#2563eb' : gap ? STATUS_COLOR.gap : '#334155'}`, borderLeft: `6px solid ${plain ? STATUS_COLOR[block.status] : '#334155'}`,
    ...(block.frame ? { boxShadow: `3px 3px 0 #fff, 4px 4px 0 1px ${LINE}` } : {}), opacity: dim ? 0.2 : 1, display: 'flex', flexDirection: 'column', justifyContent: 'center', overflow: 'visible' }}>
    <Box sx={{ display: 'flex', gap: '4px' }}>
      {icon && <Box component="svg" viewBox="0 0 24 24" aria-label={words.kind(block.kind!)} role="img" sx={{ width: 18, height: 18, flexShrink: 0, fill: INK_2 }}><path d={icon} /></Box>}
      <Typography sx={{ fontSize: 13, fontWeight: 700, lineHeight: '16px', minWidth: 0 }}>{block.title}</Typography>
    </Box>
    {block.stage && <Typography noWrap sx={{ fontSize: 11.5, lineHeight: '15px', color: INK_2 }}>{words.stage(block.stage)}</Typography>}
    {block.subtitle && <Typography sx={{ fontSize: 12, lineHeight: '15px', color: INK_2 }}>{block.subtitle}</Typography>}
    {block.facts?.map((f, i) => <Typography key={i} component="div" sx={{ fontSize: 12, lineHeight: '16px', display: 'flex', gap: '4px', whiteSpace: 'nowrap' }}><Box component="span" sx={{ color: INK_2, minWidth: 0, flexShrink: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>{words.fact(f)}:</Box>
      <Box component="span" sx={{ minWidth: 0, flexShrink: 0, maxWidth: 'calc(100% - 34px)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{f.text}</Box></Typography>)}
    <Ports editing={editing} />
  </Box>;
});

/** The frame lets every press through to what lies under it; its name is what is pressed and, while editing, dragged. */
const Frame = memo(function Frame({ data }: NodeProps<Node<FrameData>>) {
  const { frame, editing, picked, close, closeLabel } = data;
  return <Box data-testid={`diagram-frame-${frame.id}`} sx={{ width: '100%', height: '100%', boxSizing: 'border-box', border: `1.5px solid ${picked ? '#2563eb' : LINE}`, borderRadius: 2, bgcolor: 'rgba(241,245,249,0.6)' }}>
    <Box className={TITLE_BAR} sx={{ pointerEvents: 'all', display: 'inline-flex', alignItems: 'center', gap: 0.5, maxWidth: '100%', boxSizing: 'border-box', px: 1.25, py: 0.25, cursor: editing ? 'move' : 'pointer' }}>
      <Typography noWrap sx={{ fontSize: 15, fontWeight: 800, color: INK_2 }}>{frame.title}</Typography>
      {close && <Tooltip title={closeLabel}><IconButton size="small" className="nodrag" aria-label={closeLabel} data-testid={`diagram-close-${frame.id}`} onClick={(e) => { e.stopPropagation(); close(); }} sx={{ p: 0.25, color: INK_2 }}><UnfoldLessIcon sx={{ fontSize: 18 }} /></IconButton></Tooltip>}
    </Box>
    <Ports editing={editing} />
  </Box>;
});
const NODE_TYPES = { block: Block, frame: Frame };

type WireData = { route: WireRoute; label: string; color: string; onPick: () => void };
const Wire = memo(function Wire({ data, markerEnd, markerStart, style, interactionWidth }: EdgeProps<Edge<WireData>>) {
  const { route, label, color, onPick } = data!;
  return <>
    <BaseEdge path={routePath(route.points)} markerEnd={markerEnd} markerStart={markerStart} style={style} interactionWidth={interactionWidth} />
    {label && <EdgeLabelRenderer><Box onClick={onPick} sx={{ position: 'absolute', transform: `translate(-50%, -50%) translate(${route.label[0]}px, ${route.label[1]}px)`, pointerEvents: 'all', cursor: 'pointer',
      bgcolor: '#fff', color, fontSize: 11.5, fontWeight: 700, lineHeight: 1.3, px: 0.4, whiteSpace: 'nowrap', zIndex: 6 }}>{label}</Box></EdgeLabelRenderer>}
  </>;
});
const EDGE_TYPES = { wire: Wire };

type Pick = { kind: 'node' | 'group' | 'edge'; id: string } | null;
/** a part of the project that can be put on the sheet */
export interface DiagramPart { id: string; title: string; kind?: string }

export interface ProjectDiagramProps {
  name: string;
  canEdit: boolean;
  load: () => Promise<unknown>;
  /** another value reads the diagram again; zoom, hidden links and closed groups stay */
  reloadKey?: string | number;
  /** store the edited diagram; needed with canEdit.  It may answer what was stored; `false` = not stored, and the caller has said why. */
  save?: (diagram: ProjectDiagram) => Promise<unknown>;
  /** shows the close button; asks first when there are unsaved changes */
  onClose?: () => void;
  /** what Escape does (close the details, then the diagram): the dialog around it calls this */
  escape?: MutableRefObject<() => void>;
  onState?: (state: { editing: boolean; dirty: boolean }) => void;
  /** instead of the name, and before the buttons */
  left?: ReactNode;
  right?: ReactNode;
  /** the project the diagram belongs to: its own block needs no link to it */
  self?: string;
  /** parts that may be added; without it the parts on the sheet are kept by the server and cannot be taken off */
  parts?: DiagramPart[];
  /** the second line of a saved picture */
  stamp?: string;
  t: (key: string, opts?: Record<string, unknown>) => string;
}

function download(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob), a = document.createElement('a');
  a.href = url; a.download = name; a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
async function svgToPng(svg: string, width: number, height: number): Promise<Blob> {
  const scale = Math.min(2, 12_000 / Math.max(width, height), Math.sqrt(60e6 / (width * height)));   // browsers refuse a larger canvas
  const image = new Image(), url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }));
  try {
    await new Promise<void>((done, bad) => { image.onload = () => done(); image.onerror = () => bad(new Error('PNG')); image.src = url; });
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(width * scale); canvas.height = Math.round(height * scale);
    canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise<Blob>((done, bad) => canvas.toBlob((b) => (b ? done(b) : bad(new Error('PNG'))), 'image/png'));
  } finally { URL.revokeObjectURL(url); }
}

const FIT = { padding: 0.03, maxZoom: 1.4 };
const NOTHING: ReadonlySet<string> = new Set();

export default function ProjectDiagramView({ name, canEdit, load, reloadKey, save, onClose, escape, onState, left, right, self, parts, stamp, t }: ProjectDiagramProps) {
  const [stored, setStored] = useState<ProjectDiagram | null>(null);
  const [doc, setDoc] = useState<ProjectDiagram | null>(null);
  const [past, setPast] = useState<ProjectDiagram[]>([]);
  const [error, setError] = useState('');
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [pick, setPick] = useState<Pick>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [menu, setMenu] = useState<{ kind: 'add' | 'picture'; at: HTMLElement } | null>(null);
  const loader = useRef(load); loader.current = load;
  const area = useRef<HTMLDivElement>(null);
  const room = () => { const b = area.current; return b?.clientWidth && b.clientHeight ? b.clientWidth / b.clientHeight : undefined; };
  const read = (raw: unknown): ProjectDiagram => arrange(adopt(parseDiagram(raw)), false, room());
  const latest = useRef(doc); latest.current = doc;
  const known = useRef<Set<string>>(new Set());

  /** a group starts closed when the diagram says so; what the reader opened stays open when it is read again */
  const show = useCallback((d: ProjectDiagram) => {
    const fresh = d.groups.filter((g) => !known.current.has(g.id)), shut = fresh.filter((g) => g.closed).map((g) => g.id);
    fresh.forEach((g) => known.current.add(g.id));
    if (shut.length) setClosed((c) => new Set([...c, ...shut]));
    setStored(d); setDoc(d); setPast([]);
  }, []);
  useEffect(() => {
    let live = true;
    loader.current().then((raw) => { if (live) { show(read(raw)); setError(''); } })
      .catch((e: unknown) => { if (live) setError(t('diagram.unreadable', { reason: e instanceof Error ? e.message : String(e) })); });
    return () => { live = false; };
  }, [reloadKey]);   // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = doc !== stored;
  const close = () => { if (!dirty || window.confirm(t('diagram.discard'))) onClose?.(); };
  useEffect(() => { if (escape) escape.current = () => { if (pick) setPick(null); else close(); }; });
  const tell = useRef(onState); tell.current = onState;
  useEffect(() => { tell.current?.({ editing, dirty }); }, [editing, dirty]);

  // -- changes ------------------------------------------------------------------------------------------------------------------------------
  const step = useRef('');   // changes with one name (a drag, the letters of one field) are one step back
  const change = useCallback((next: (d: ProjectDiagram) => ProjectDiagram, key = '') => {
    const d = latest.current; if (!d) return;
    const n = next(d); if (n === d) return;
    if (!key || key !== step.current) setPast((p) => [...p.slice(1 - UNDO_STEPS), d]);
    step.current = key; latest.current = n; setDoc(n);
  }, []);
  const undo = () => { const d = past[past.length - 1]; if (!d) return; step.current = ''; setPast(past.slice(0, -1)); setDoc(d); };
  const leave = () => { if (dirty && !window.confirm(t('diagram.discard'))) return; setDoc(stored); setPast([]); setPick(null); setEditing(false); };

  // -- what is drawn ------------------------------------------------------------------------------------------------------------------------
  const words = useMemo(() => diagramWords(t), [t]);
  const v = useMemo(() => (doc ? withPorts(closeGroups(worded(doc, words), editing ? NOTHING : closed)) : null), [doc, words, editing, closed]);
  const drawn = useRef(v); drawn.current = v;
  const lit = useMemo(() => {
    if (!v || !pick || editing) return null;   // nothing is dimmed while drawing
    if (pick.kind === 'node') return traceNode(v, pick.id);
    if (pick.kind === 'edge') { const e = v.edges.find((x) => x.id === pick.id); return e ? { nodes: new Set([e.from, e.to]), edges: new Set([e.id]) } : null; }
    const own = inside(v, pick.id).add(pick.id), wires = v.edges.filter((e) => own.has(e.from) || own.has(e.to));
    return { nodes: new Set([...own, ...wires.flatMap((e) => [e.from, e.to])]), edges: new Set(wires.map((e) => e.id)) };
  }, [v, pick, editing]);

  const blocks = useMemo(() => new Set(v?.nodes.map((n) => n.id)), [v]);
  const nodes = useMemo<Node[]>(() => {
    if (!v) return [];
    const above = new Map(v.groups.map((g) => [g.id, g.group]));
    const depth = (id: string | undefined): number => (id ? 1 + depth(above.get(id)) : 0);
    return [
      ...v.groups.map((g) => ({ id: FRAME + g.id, type: 'frame', position: { x: g.x, y: g.y }, width: g.w, height: g.h, zIndex: depth(g.group) - 50, draggable: editing, dragHandle: `.${TITLE_BAR}`, selectable: false, style: { pointerEvents: 'none' as const },
        data: { frame: g, editing, picked: pick?.kind === 'group' && pick.id === g.id, closeLabel: t('diagram.closeGroup'),
          close: !editing && closable(v, g.id) ? () => { setClosed((c) => new Set(c).add(g.id)); setPick(null); } : undefined } })),
      ...v.nodes.map((n) => ({ id: n.id, type: 'block', position: { x: n.x, y: n.y }, width: n.w, height: n.h, draggable: editing, selected: pick?.kind === 'node' && pick.id === n.id,
        data: { block: n, dim: !!lit && !lit.nodes.has(n.id), editing, words } })),
    ];
  }, [v, editing, lit, pick, words, t]);
  // routes follow the geometry only; while a block is being dragged the old ones stay and its own wires are drawn anew when it is dropped
  const [dragging, setDragging] = useState(false);
  const geometry = useMemo(() => (v ? JSON.stringify([v.groups.map((g) => [g.id, g.x, g.y, g.w, g.h, g.title]), v.nodes.map((n) => [n.id, n.x, n.y, n.w, n.h]), v.edges.map((e) => [e.id, e.from, e.fromPort, e.to, e.toPort, e.layer, wireLabel(e)])]) : ''), [v]);
  const kept = useRef<Map<string, WireRoute>>(new Map());
  const routes = useMemo(() => {
    const d = drawn.current;
    if (d && !dragging) kept.current = routeWires(d, d.edges.filter((e) => !hidden.has(e.layer)));
    return kept.current;
  }, [geometry, dragging, hidden]);   // eslint-disable-line react-hooks/exhaustive-deps
  const edges = useMemo<Edge[]>(() => {
    if (!v) return [];
    const layers = new Map(v.layers.map((l) => [l.id, l])), end = (id: string) => (blocks.has(id) ? id : FRAME + id);
    return v.edges.filter((e) => !hidden.has(e.layer) && routes.has(e.id)).map((e) => {
      const color = layers.get(e.layer)?.color ?? INK_2; const on = lit?.edges.has(e.id); const dim = !!lit && !on;
      const line = layers.get(e.layer)?.line, wrong = !!(e.mismatch?.length || e.issues?.length);
      const mark = wrong ? '⚠ ' : line && e.status === 'gap' ? '? ' : '';   // a layer with its own line style keeps it: the unsolved wire is marked at its label
      const arrow = { type: MarkerType.ArrowClosed, color, width: 9, height: 9, strokeWidth: 1 };
      return { id: e.id, source: end(e.from), target: end(e.to), sourceHandle: e.fromPort, targetHandle: e.toPort, type: 'wire', data: { route: routes.get(e.id)!, label: dim ? '' : `${mark}${wireLabel(e)}`.trim(), color: wrong ? WARN : color, onPick: () => setPick({ kind: 'edge', id: e.id }) }, interactionWidth: 18, zIndex: on ? 5 : 1,
        style: { stroke: color, strokeWidth: on ? 4 : layers.get(e.layer)?.power ? 3 : 2, strokeDasharray: line ? DASH[line] : e.status === 'gap' ? '7 5' : undefined, opacity: dim ? 0.12 : 1, cursor: 'pointer' },
        markerEnd: arrow, ...(e.both ? { markerStart: { ...arrow, orient: 'auto-start-reverse' } } : {}) };
    });
  }, [v, blocks, hidden, lit, routes]);

  // The details take a part of the screen: the whole diagram is fitted again, or, after the reader has zoomed, and on a phone, what was clicked is brought into view.
  const flow = useRef<ReactFlowInstance | null>(null);
  const zoomed = useRef(false);
  useEffect(() => {
    if (!area.current) return undefined;
    let timer = 0;   // a moment later: the drawing learns its new size from an observer of its own
    const seen = new ResizeObserver(() => { window.clearTimeout(timer); timer = window.setTimeout(() => { if (!zoomed.current) void flow.current?.fitView(FIT); }, 80); });
    seen.observe(area.current); return () => { window.clearTimeout(timer); seen.disconnect(); };
  }, []);
  const pickKey = pick ? `${pick.kind}:${pick.id}` : '', openKey = editing ? 'all' : [...closed].join(' ');
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const f = flow.current, box = area.current?.getBoundingClientRect(), d = drawn.current;
      if (!f || !box || !d) return;
      const narrow = box.width < 800;
      if (!zoomed.current && !(narrow && pickKey)) { void f.fitView({ ...FIT, duration: 200 }); return; }
      const id = pickKey.slice(pickKey.indexOf(':') + 1);
      const n = pickKey.startsWith('node:') ? d.nodes.find((x) => x.id === id) : pickKey.startsWith('group:') ? d.groups.find((x) => x.id === id) : undefined;
      const at = n ? [n.x + n.w / 2, n.y + n.h / 2] : kept.current.get(id)?.label;
      if (!at) return;
      const s = f.flowToScreenPosition({ x: at[0], y: at[1] });
      const seen = s.x > box.left + 60 && s.x < box.right - 60 && s.y > box.top + 40 && s.y < box.bottom - 40;
      if (!seen || (narrow && f.getZoom() < 0.5)) void f.setCenter(at[0], at[1], { zoom: Math.max(f.getZoom(), narrow ? 0.7 : 0), duration: 200 });
    }, 60);
    return () => window.clearTimeout(timer);
  }, [pickKey, openKey]);

  // -- editing ------------------------------------------------------------------------------------------------------------------------------
  const patchNode = (id: string, p: Partial<DiagramNode>) => change((d) => ({ ...d, nodes: d.nodes.map((n) => (n.id === id ? { ...n, ...p } : n)) }), `node:${id}:${Object.keys(p).join()}`);
  const patchGroup = (id: string, p: Partial<DiagramGroup>) => change((d) => ({ ...d, groups: d.groups.map((g) => (g.id === id ? { ...g, ...p } : g)) }), `group:${id}:${Object.keys(p).join()}`);
  const patchEdge = (id: string, p: Partial<DiagramEdge>) => change((d) => ({ ...d, edges: d.edges.map((e) => (e.id === id ? { ...e, ...p } : e)) }), `edge:${id}:${Object.keys(p).join()}`);
  const onNodesChange = useCallback((changes: NodeChange[]) => {
    const moved = changes.flatMap((c) => (c.type === 'position' && c.position ? [[c.id, c.position] as const] : []));
    if (moved.length) change((d) => moved.reduce((at, [rf, p]) => {
      const frame = rf.startsWith(FRAME), id = frame ? rf.slice(FRAME.length) : rf, row = (frame ? at.groups : at.nodes).find((r) => r.id === id);
      const dx = row ? Math.round(p.x) - row.x : 0, dy = row ? Math.round(p.y) - row.y : 0;
      return dx || dy ? moveRow(at, id, dx, dy) : at;
    }, d), 'drag');
  }, [change]);
  const onConnect = (c: Connection) => {
    if (!doc || !doc.layers.length || c.source === c.target) return;
    const id = freshId('wire', doc.edges.map((e) => e.id)), end = (s: string) => (s.startsWith(FRAME) ? s.slice(FRAME.length) : s);
    const layer = doc.layers.find((l) => !hidden.has(l.id)) ?? doc.layers[0];
    change((d) => ({ ...d, edges: [...d.edges, { id, from: end(c.source), to: end(c.target), ...(c.sourceHandle ? { fromPort: c.sourceHandle } : {}), ...(c.targetHandle ? { toPort: c.targetHandle } : {}), layer: layer.id, label: '', status: 'open', params: [], open: [] }] }));
    setPick({ kind: 'edge', id });
  };
  const add = (box: Partial<DiagramNode> & { title: string }) => {
    if (!doc) return;
    const id = box.id ?? freshId('block', [...doc.nodes, ...doc.groups].map((n) => n.id));
    const at = area.current?.getBoundingClientRect();
    const c = at && flow.current ? flow.current.screenToFlowPosition({ x: at.left + at.width / 2, y: at.top + at.height / 2 }) : { x: 0, y: 0 };
    change((d) => arrange({ ...d, nodes: [...d.nodes, { x: Math.round(c.x - 95), y: Math.round(c.y - 32), w: 190, h: 0, status: 'open', params: [], open: [], ...box, id }] }));
    setPick({ kind: 'node', id }); setMenu(null);
  };
  const store = async () => {
    if (!doc || !save) return;
    setSaving(true); setError('');
    try {
      const answer = await save(parseDiagram(doc));
      if (answer === false) return;
      if (answer && typeof answer === 'object') show(read(answer)); else { setStored(doc); setPast([]); }
      setEditing(false);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setSaving(false); }
  };
  const picture = async (kind: 'svg' | 'png') => {
    setMenu(null);
    if (!v) return;
    const { svg, width, height } = diagramSvg(v, routes, words, { title: heading, line: stamp }), file = heading.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, ' ').trim() || 'diagram';
    try { download(kind === 'svg' ? new Blob([svg], { type: 'image/svg+xml' }) : await svgToPng(svg, width, height), `${file}.${kind}`); }
    catch { setError(t('diagram.pictureFailed')); }
  };

  // -- the details --------------------------------------------------------------------------------------------------------------------------
  const heading = doc?.title ? `${doc.title}${doc.revision ? `, ${doc.revision}` : ''}` : name;
  const node = pick?.kind === 'node' ? v?.nodes.find((n) => n.id === pick.id) : undefined;
  const group = pick?.kind === 'group' ? v?.groups.find((g) => g.id === pick.id) : undefined;
  const edge = pick?.kind === 'edge' ? v?.edges.find((e) => e.id === pick.id) : undefined;
  const title = (id: string) => (v?.nodes.find((n) => n.id === id) ?? v?.groups.find((g) => g.id === id))?.title ?? id;
  const wires = node || group ? v!.edges.filter((e) => e.from === pick!.id || e.to === pick!.id) : [];
  const item = node ?? edge, any = item ?? group, described = node ?? group;
  const plain = !!node && isPlain(node), named = plain || (!!group && !group.part);
  const standing = v?.nodes.some(isPlain) ?? false;   // only a box or a wire that somebody drew has a status
  const removable = edge || (node ? !node.role && (!node.part || !!parts) : !!group && !group.part);
  const remove = () => {
    if (!pick || !removable) return;
    change((d) => (pick.kind === 'edge' ? { ...d, edges: d.edges.filter((e) => e.id !== pick.id) } : withoutNode(d, pick.id)));
    setPick(null);
  };
  const missing = (parts ?? []).filter((p) => ![...(doc?.nodes ?? []), ...(doc?.groups ?? [])].some((b) => b.part === p.id));
  const patchItem = (p: Partial<DiagramNode> & Partial<DiagramEdge>) => { if (node) patchNode(node.id, p); else if (edge) patchEdge(edge.id, p); else if (group) patchGroup(group.id, { note: p.note }); };
  const field = (label: string, value: string, onChange: (s: string) => void, multiline = false) =>
    <TextField size="small" fullWidth label={label} value={value} multiline={multiline} minRows={multiline ? 3 : undefined} onChange={(e) => onChange(e.target.value)} />;
  const factRows = (rows: DiagramFact[] | undefined) => rows?.map((f, i) => <tr key={`f${i}`}><td>{words.fact(f)}</td><td>{f.text}</td></tr>);
  const linkTo = described?.project ?? described?.part;

  const keys = useRef<(e: KeyboardEvent) => void>(() => {});
  keys.current = (e) => {
    const at = e.target as HTMLElement | null;
    if (!area.current?.offsetParent || at?.closest?.('input, textarea, select, [contenteditable], [role="menu"], [role="listbox"]')) return;
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z') { e.preventDefault(); undo(); }
    else if (e.key === 'Delete') remove();
  };
  useEffect(() => { if (!editing) return; const on = (e: KeyboardEvent) => keys.current(e); window.addEventListener('keydown', on); return () => window.removeEventListener('keydown', on); }, [editing]);
  const click = (_: MouseEvent, n: Node) => {
    if (n.type === 'frame') { setPick({ kind: 'group', id: n.id.slice(FRAME.length) }); return; }
    if (!v?.nodes.find((x) => x.id === n.id)?.frame) { setPick({ kind: 'node', id: n.id }); return; }
    setClosed((c) => { const s = new Set(c); s.delete(n.id); return s; }); setPick({ kind: 'group', id: n.id });   // a closed group opens in place
  };
  const legend = v?.layers.filter((l) => editing || v.edges.some((e) => e.layer === l.id)) ?? [];

  return <Box data-testid="project-diagram" sx={{ display: 'flex', flexDirection: 'column', width: '100%', height: '100%', minHeight: 0 }}>
    <Stack direction="row" sx={{ alignItems: 'center', gap: 1, px: 1.5, py: 0.75, borderBottom: '1px solid var(--line-soft)', flexWrap: 'wrap' }}>
      {left ?? <Tooltip title={[name, doc?.note].filter(Boolean).join('. ')}><Typography sx={{ fontWeight: 700, fontSize: 15 }}>{heading}</Typography></Tooltip>}
      <Stack direction="row" sx={{ alignItems: 'center', gap: 1, minWidth: 0, flexWrap: { xs: 'nowrap', md: 'wrap' }, overflowX: { xs: 'auto', md: 'visible' } }}>
        {legend.map((l) => { const on = !hidden.has(l.id); return <Chip key={l.id} size="small" clickable data-testid={`diagram-layer-${l.id}`} label={l.title} aria-pressed={on}
          icon={<svg width="26" height="6" style={{ marginLeft: 8, color: 'inherit' }} aria-hidden><path d="M0 3h26" stroke="currentColor" strokeWidth={l.power ? 3 : 2} strokeDasharray={l.line === 'dashed' ? '7 3' : l.line === 'dotted' ? '2 3' : undefined} /></svg>}
          onClick={() => setHidden((h) => { const n = new Set(h); if (on) n.add(l.id); else n.delete(l.id); return n; })}
          sx={{ flexShrink: 0, fontWeight: 700, color: on ? '#fff' : l.color, bgcolor: on ? l.color : 'transparent', border: `1.5px solid ${l.color}`, '&:hover': { bgcolor: on ? l.color : 'transparent', opacity: 0.85 } }} />; })}
        {standing && STATUSES.map((s) => <Stack key={s} direction="row" sx={{ alignItems: 'center', gap: 0.5, flexShrink: 0 }}><Box sx={{ width: 6, height: 16, bgcolor: STATUS_COLOR[s] }} /><Typography sx={{ fontSize: 12 }}>{t(`diagram.status.${s}`)}</Typography></Stack>)}
      </Stack>
      <Stack direction="row" sx={{ ml: 'auto', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        {editing && <>
          <Button size="small" startIcon={<AddIcon />} data-testid="diagram-add" onClick={(e) => setMenu({ kind: 'add', at: e.currentTarget })}>{t('diagram.addBlock')}</Button>
          <Tooltip title={t('diagram.arrangeTip')}><Button size="small" startIcon={<AccountTreeOutlinedIcon />} data-testid="diagram-arrange" onClick={() => { change((d) => arrange(d, true, room())); zoomed.current = false; window.setTimeout(() => void flow.current?.fitView({ ...FIT, duration: 200 }), 60); }}>{t('diagram.arrange')}</Button></Tooltip>
          <Tooltip title={t('diagram.undo')}><span><IconButton size="small" disabled={!past.length} aria-label={t('diagram.undo')} data-testid="diagram-undo" onClick={undo}><UndoIcon fontSize="small" /></IconButton></span></Tooltip>
          <Button size="small" onClick={leave}>{t('diagram.cancel')}</Button>
          <Button size="small" variant="contained" disabled={saving || !dirty} data-testid="diagram-save" onClick={() => void store()}>{t('diagram.save')}</Button>
        </>}
        {!editing && right}
        {doc && !editing && <Tooltip title={t('diagram.picture')}><IconButton size="small" aria-label={t('diagram.picture')} data-testid="diagram-picture" onClick={(e) => setMenu({ kind: 'picture', at: e.currentTarget })}><FileDownloadOutlinedIcon fontSize="small" /></IconButton></Tooltip>}
        {canEdit && save && doc && !editing && <Tooltip title={t('diagram.editTip')}><Button size="small" startIcon={<EditOutlinedIcon />} data-testid="diagram-edit" sx={{ display: { xs: 'none', sm: 'inline-flex' } }} onClick={() => { step.current = ''; setPick(null); setEditing(true); }}>{t('diagram.edit')}</Button></Tooltip>}
        {onClose && <IconButton size="small" aria-label={t('diagram.close')} onClick={close}><CloseIcon fontSize="small" /></IconButton>}
      </Stack>
    </Stack>
    <Menu open={menu?.kind === 'picture'} anchorEl={menu?.at} onClose={() => setMenu(null)}>
      {(['png', 'svg'] as const).map((k) => <MenuItem key={k} data-testid={`diagram-picture-${k}`} onClick={() => void picture(k)}>{k.toUpperCase()}</MenuItem>)}
    </Menu>
    <Menu open={menu?.kind === 'add'} anchorEl={menu?.at} onClose={() => setMenu(null)} slotProps={{ paper: { sx: { maxHeight: 420 } } }}>
      {missing.length > 0 && <ListSubheader>{t('diagram.addPart')}</ListSubheader>}
      {missing.map((p) => <MenuItem key={p.id} onClick={() => add({ id: `p-${p.id}`, title: p.title, part: p.id, kind: p.kind, w: 0 })}>{p.title}</MenuItem>)}
      {missing.length > 0 && <ListSubheader>{t('diagram.addBox')}</ListSubheader>}
      {KINDS.map((k) => <MenuItem key={k} data-testid={`diagram-add-${k}`} onClick={() => add({ title: k === 'other' ? t('diagram.newBlock') : words.kind(k), kind: k })}>
        <Box component="svg" viewBox="0 0 24 24" sx={{ width: 18, height: 18, mr: 1, fill: 'currentColor' }}><path d={KIND_ICON[k]} /></Box>{words.kind(k)}</MenuItem>)}
    </Menu>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: { xs: 'column', md: 'row' } }}>
      <Box ref={area} sx={{ flex: 1, minWidth: 0, minHeight: 0, bgcolor: '#fff' }}>
        {!doc && !error && <Stack sx={{ height: '100%', alignItems: 'center', justifyContent: 'center' }}><CircularProgress size={28} /></Stack>}
        {doc && <ReactFlow nodes={nodes} edges={edges} nodeTypes={NODE_TYPES} edgeTypes={EDGE_TYPES} onInit={(f) => { flow.current = f; }} onMove={(e) => { if (e && e.type !== 'mousedown' && e.type !== 'mouseup') zoomed.current = true; }}
          onNodeDragStart={() => { step.current = ''; setDragging(true); }} onNodeDragStop={(_, n) => { change((d) => settle(d, n.type === 'frame' ? n.id.slice(FRAME.length) : n.id), 'drag'); step.current = ''; setDragging(false); }}
          colorMode="light" fitView fitViewOptions={FIT} minZoom={0.05} maxZoom={2.5} connectionMode={ConnectionMode.Loose}
          nodesConnectable={editing} deleteKeyCode={null} onNodesChange={onNodesChange} onConnect={onConnect} proOptions={{ hideAttribution: true }}
          onNodeClick={click} onEdgeClick={(_, e) => setPick({ kind: 'edge', id: e.id })} onPaneClick={() => setPick(null)}>
          <Background gap={24} color="#e2e8f0" /><Controls showInteractive={false} onZoomIn={() => { zoomed.current = true; }} onZoomOut={() => { zoomed.current = true; }} onFitView={() => { zoomed.current = false; }} />
        </ReactFlow>}
      </Box>
      {any && <Box data-testid="diagram-details" sx={{ width: { xs: '100%', md: 340 }, maxHeight: { xs: '45%', md: 'none' }, overflow: 'auto', boxSizing: 'border-box', flexShrink: 0, p: 1.5, borderLeft: '1px solid var(--line-soft)', borderTop: { xs: '1px solid var(--line-soft)', md: 0 }, overflowWrap: 'anywhere' }}>
        <Stack direction="row" sx={{ alignItems: 'flex-start', gap: 1, mb: 1 }}>
          <Typography sx={{ flex: 1, fontWeight: 700, fontSize: 15 }}>{described ? described.title : wireLabel(edge!) || `${title(edge!.from)} - ${title(edge!.to)}`}</Typography>
          {editing && removable && <Tooltip title={t('diagram.delete')}><IconButton size="small" color="error" aria-label={t('diagram.delete')} onClick={remove}><DeleteOutlineIcon fontSize="small" /></IconButton></Tooltip>}
          <IconButton size="small" aria-label={t('diagram.closeDetails')} onClick={() => setPick(null)}><CloseIcon fontSize="small" /></IconButton>
        </Stack>
        {editing ? <Stack sx={{ gap: 1.25 }}>
          {described && named && field(t('diagram.title'), described.title, (s) => (node ? patchNode(node.id, { title: s }) : patchGroup(group!.id, { title: s })))}
          {node && plain && <TextField select size="small" label={t('diagram.kind')} value={node.kind && KINDS.includes(node.kind) ? node.kind : 'other'} onChange={(e) => patchNode(node.id, { kind: e.target.value })}>{KINDS.map((k) => <MenuItem key={k} value={k}>{words.kind(k)}</MenuItem>)}</TextField>}
          {node && plain && field(t('diagram.subtitle'), node.subtitle ?? '', (s) => patchNode(node.id, { subtitle: s }))}
          {edge && field(t('diagram.label'), edge.label, (s) => patchEdge(edge.id, { label: s }))}
          {edge && <TextField select size="small" label={t('diagram.layer')} value={edge.layer} onChange={(e) => patchEdge(edge.id, { layer: e.target.value })}>{v!.layers.map((l) => <MenuItem key={l.id} value={l.id}>{l.title}</MenuItem>)}</TextField>}
          {edge && <TextField select size="small" label={t('diagram.direction')} value={edge.both ? 'both' : 'one'} onChange={(e) => patchEdge(edge.id, { both: e.target.value === 'both' })}>
            <MenuItem value="one">{t('diagram.oneWay')}</MenuItem><MenuItem value="both">{t('diagram.bothWays')}</MenuItem></TextField>}
          {item && (plain || edge) && <TextField select size="small" label={t('diagram.statusLabel')} value={item.status} onChange={(e) => patchItem({ status: e.target.value as DiagramStatus })}>{STATUSES.map((s) => <MenuItem key={s} value={s}>{t(`diagram.status.${s}`)}</MenuItem>)}</TextField>}
          {item && (plain || edge) && <ParamsField key={item.id} label={t('diagram.params')} value={paramsToText(item.params)} onCommit={(s) => patchItem({ params: textToParams(s) })} />}
          {field(t('diagram.note'), any.note ?? '', (s) => patchItem({ note: s }), true)}
          {item && <ParamsField key={`${item.id}:open`} label={t('diagram.openPoints')} value={item.open.join('\n')} onCommit={(s) => patchItem({ open: s.split('\n').map((x) => x.trim()).filter(Boolean) })} />}
          {group && closable(v!, group.id) && group.part !== self && <FormControlLabel control={<Switch size="small" checked={!!group.closed} onChange={(e) => {
            const on = e.target.checked; patchGroup(group.id, { closed: on || undefined }); setClosed((c) => { const s = new Set(c); if (on) s.add(group.id); else s.delete(group.id); return s; }); }} />} label={t('diagram.startsClosed')} slotProps={{ typography: { sx: { fontSize: 13 } } }} />}
        </Stack> : <>
          {described?.kind && <Typography sx={{ fontSize: 13, mb: 1 }}>{[words.kind(described.kind), described.stage && words.stage(described.stage)].filter(Boolean).join(', ')}</Typography>}
          {item && (plain || (edge && standing)) && <Typography sx={{ fontSize: 13, fontWeight: 700, color: STATUS_COLOR[item.status], mb: 1 }}>{t(`diagram.status.${item.status}`)}</Typography>}
          {edge && <Typography sx={{ fontSize: 13, mb: 1 }}>{`${title(edge.from)} ${edge.both ? '↔' : '→'} ${title(edge.to)}`}</Typography>}
          <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse', '& td': { fontSize: 13, py: 0.4, pr: 1, verticalAlign: 'top', borderBottom: '1px solid var(--line-soft)' }, '& td:first-of-type': { color: 'var(--text-2)', width: '42%' } }}>
            <tbody>{factRows(edge ? edge.carries : described?.facts)}{item?.params.map(([k, x], i) => <tr key={i}><td>{k}</td><td>{x}</td></tr>)}</tbody></Box>
          {(edge?.mismatch || edge?.issues) && <Alert severity="warning" sx={{ mt: 1, fontSize: 13 }}><b>{t('diagram.mismatch')}</b>{edge.issues?.map((m, i) => <div key={`i${i}`}>{words.issue(m, title(edge.from), title(edge.to))}</div>)}{edge.mismatch?.map((m, i) => <div key={i}>{m}</div>)}</Alert>}
          {any.note && <Typography sx={{ fontSize: 13, mt: 1, whiteSpace: 'pre-line' }}>{any.note}</Typography>}
          {!!item?.open.length && <><Typography sx={{ fontSize: 13, fontWeight: 700, mt: 1.5 }}>{t('diagram.openPoints')}</Typography>
            <Box component="ul" sx={{ m: 0, pl: 2.5, fontSize: 13 }}>{item.open.map((o, i) => <li key={i}>{o}</li>)}</Box></>}
          {wires.length > 0 && <><Typography sx={{ fontSize: 13, fontWeight: 700, mt: 1.5 }}>{t('diagram.connections')}</Typography>
            {wires.map((w) => { const out = w.from === pick!.id, carried = wireLabel(w) || v!.layers.find((l) => l.id === w.layer)?.title; return <Link key={w.id} component="button" type="button" onClick={() => setPick({ kind: 'edge', id: w.id })} sx={{ display: 'block', textAlign: 'left', fontSize: 13, py: 0.25 }}>
              {`${w.both ? '↔' : out ? '→' : '←'} ${title(out ? w.to : w.from)}: ${carried}`}</Link>; })}</>}
          {linkTo && linkTo !== self && <Link href={`/projects/${linkTo}`} target="_blank" rel="noopener" sx={{ display: 'block', mt: 1.5, fontSize: 13 }}>{t('diagram.specification')}</Link>}
        </>}
      </Box>}
    </Box>
  </Box>;
}

/** A list typed as lines: committed when the field is left, so a half-typed line is not rewritten under the cursor. */
function ParamsField({ label, value, onCommit }: { label: string; value: string; onCommit: (v: string) => void }) {
  const [text, setText] = useState(value);
  return <TextField size="small" fullWidth multiline minRows={3} label={label} value={text} onChange={(e) => setText(e.target.value)} onBlur={() => { if (text !== value) onCommit(text); }} />;
}
