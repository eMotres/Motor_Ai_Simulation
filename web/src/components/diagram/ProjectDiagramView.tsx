/** A project's system diagram, filling the box it stands in (a page, or ProjectDiagramDialog): blocks, wires in layers, the details of what is clicked, and editing for those who may
 *  change the project's documents.  Saving files a new edition of the same document (docs/PROJECT_DIAGRAM.md). */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, IconButton, Link, MenuItem, Stack, TextField, Tooltip, Typography } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import AddIcon from '@mui/icons-material/Add';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import { Background, BaseEdge, ConnectionMode, Controls, EdgeLabelRenderer, Handle, MarkerType, Position, ReactFlow } from '@xyflow/react';
import type { Connection, Edge, EdgeProps, Node, NodeChange, NodeProps, ReactFlowInstance } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { freshId, paramsToText, parseDiagram, SLOTS, textToParams, traceNode, withoutNode } from './projectDiagram';
import type { DiagramEdge, DiagramLine, DiagramNode, DiagramStatus, ProjectDiagram } from './projectDiagram';
import { routePath, routeWires } from './routeWires';
import type { WireRoute } from './routeWires';

const STATUS_COLOR: Record<DiagramStatus, string> = { decided: '#15803d', open: '#b45309', gap: '#b91c1c' };
const STATUSES: DiagramStatus[] = ['decided', 'open', 'gap'];
const SIDES = [['l', Position.Left], ['r', Position.Right], ['t', Position.Top], ['b', Position.Bottom]] as const;
const INK = '#111827', INK_2 = '#475569', LINE = '#cbd5e1';

const DASH: Record<DiagramLine, string | undefined> = { solid: undefined, dashed: '12 6', dotted: '2 5' };

type BlockData = { block: DiagramNode; dim: boolean; editing: boolean };
type FrameData = { title: string };

const Block = memo(function Block({ data, selected }: NodeProps<Node<BlockData>>) {
  const { block, dim, editing } = data;
  return <Box data-testid={`diagram-block-${block.id}`} sx={{ width: block.w, height: block.h, boxSizing: 'border-box', px: 1, py: 0.5, bgcolor: '#fff', color: INK, borderRadius: 1,
    border: `2px ${block.status === 'gap' ? 'dashed' : 'solid'} ${selected ? '#2563eb' : block.status === 'gap' ? STATUS_COLOR.gap : '#334155'}`,
    borderLeft: `6px solid ${STATUS_COLOR[block.status]}`, opacity: dim ? 0.2 : 1, display: 'flex', flexDirection: 'column', justifyContent: 'center', overflow: 'visible' }}>
    <Typography sx={{ fontSize: 13, fontWeight: 700, lineHeight: 1.2 }}>{block.title}</Typography>
    {block.subtitle && <Typography sx={{ fontSize: 12, lineHeight: 1.25, color: INK_2 }}>{block.subtitle}</Typography>}
    {SIDES.map(([side, position]) => Array.from({ length: SLOTS }, (_, i) => <Handle key={`${side}${i + 1}`} id={`${side}${i + 1}`} type="source" position={position}
      isConnectable={editing} style={{ [side === 'l' || side === 'r' ? 'top' : 'left']: `${((i + 1) * 100) / (SLOTS + 1)}%`, width: 7, height: 7, background: '#64748b', opacity: editing ? 1 : 0 }} />))}
  </Box>;
});

const Frame = memo(function Frame({ data }: NodeProps<Node<FrameData>>) {
  return <Box sx={{ width: '100%', height: '100%', boxSizing: 'border-box', border: `1.5px solid ${LINE}`, borderRadius: 2, bgcolor: 'rgba(241,245,249,0.6)', px: 1.25, py: 0.5 }}>
    <Typography sx={{ fontSize: 15, fontWeight: 800, color: INK_2, whiteSpace: 'nowrap' }}>{data.title}</Typography>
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

type Pick = { kind: 'node' | 'edge'; id: string } | null;

export interface ProjectDiagramProps {
  name: string;
  canEdit: boolean;
  load: () => Promise<unknown>;
  /** store the diagram as the new edition of the document; the page reloads its list */
  save: (diagram: ProjectDiagram) => Promise<void>;
  /** shows the close button; asks first when there are unsaved changes */
  onClose?: () => void;
  /** what Escape does (close the details, then the diagram): the dialog around it calls this */
  escape?: MutableRefObject<() => void>;
  t: (key: string, opts?: Record<string, unknown>) => string;
}

export default function ProjectDiagramView({ name, canEdit, load, save, onClose, escape, t }: ProjectDiagramProps) {
  const [stored, setStored] = useState<ProjectDiagram | null>(null);
  const [doc, setDoc] = useState<ProjectDiagram | null>(null);
  const [error, setError] = useState('');
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [pick, setPick] = useState<Pick>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const loader = useRef(load); loader.current = load;

  useEffect(() => {
    let live = true;
    loader.current().then((raw) => { const d = parseDiagram(raw); if (live) { setStored(d); setDoc(d); } })
      .catch((e: unknown) => { if (live) setError(t('diagram.unreadable', { reason: e instanceof Error ? e.message : String(e) })); });
    return () => { live = false; };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = doc !== stored;
  const close = () => { if (!dirty || window.confirm(t('diagram.discard'))) onClose?.(); };
  useEffect(() => { if (escape) escape.current = () => { if (pick) setPick(null); else close(); }; });
  const lit = useMemo(() => {
    if (!doc || !pick || editing) return null;   // nothing is dimmed while drawing
    if (pick.kind === 'node') return traceNode(doc, pick.id);
    const e = doc.edges.find((x) => x.id === pick.id);
    return e ? { nodes: new Set([e.from, e.to]), edges: new Set([e.id]) } : null;
  }, [doc, pick, editing]);

  const nodes = useMemo<Node[]>(() => (doc ? [
    ...doc.groups.map((g) => ({ id: `group:${g.id}`, type: 'frame', position: { x: g.x, y: g.y }, width: g.w, height: g.h, zIndex: -1, draggable: false, selectable: false, connectable: false, data: { title: g.title } })),
    ...doc.nodes.map((n) => ({ id: n.id, type: 'block', position: { x: n.x, y: n.y }, width: n.w, height: n.h, draggable: editing, selected: pick?.kind === 'node' && pick.id === n.id,
      data: { block: n, dim: !!lit && !lit.nodes.has(n.id), editing } })),
  ] : []), [doc, editing, lit, pick]);
  // routes follow the geometry only; while a block is being dragged the old ones stay and its own wires are drawn anew when it is dropped
  const [dragging, setDragging] = useState(false);
  const geometry = useMemo(() => (doc ? JSON.stringify([doc.groups.map((g) => [g.x, g.y, g.w, g.h]), doc.nodes.map((n) => [n.id, n.x, n.y, n.w, n.h]), doc.edges.map((e) => [e.id, e.from, e.fromPort, e.to, e.toPort, e.layer, e.label])]) : ''), [doc]);
  const latest = useRef(doc); latest.current = doc;
  const kept = useRef<Map<string, WireRoute>>(new Map());
  const routes = useMemo(() => {
    const d = latest.current;
    if (d && !dragging) kept.current = routeWires(d, d.edges.filter((e) => !hidden.has(e.layer)));
    return kept.current;
  }, [geometry, dragging, hidden]);   // eslint-disable-line react-hooks/exhaustive-deps
  const edges = useMemo<Edge[]>(() => {
    if (!doc) return [];
    const layers = new Map(doc.layers.map((l) => [l.id, l]));
    return doc.edges.filter((e) => !hidden.has(e.layer) && routes.has(e.id)).map((e) => {
      const color = layers.get(e.layer)?.color ?? INK_2; const on = lit?.edges.has(e.id); const dim = !!lit && !on;
      const line = layers.get(e.layer)?.line;
      const mark = e.mismatch?.length ? '⚠ ' : line && e.status === 'gap' ? '? ' : '';   // a layer with its own line style keeps it: the unsolved wire is marked at its label
      const arrow = { type: MarkerType.ArrowClosed, color, width: 9, height: 9, strokeWidth: 1 };
      return { id: e.id, source: e.from, target: e.to, sourceHandle: e.fromPort, targetHandle: e.toPort, type: 'wire', data: { route: routes.get(e.id)!, label: dim ? '' : `${mark}${e.label}`.trim(), color, onPick: () => setPick({ kind: 'edge', id: e.id }) }, interactionWidth: 18, zIndex: on ? 5 : 1,
        style: { stroke: color, strokeWidth: on ? 4 : layers.get(e.layer)?.power ? 3 : 2, strokeDasharray: line ? DASH[line] : e.status === 'gap' ? '7 5' : undefined, opacity: dim ? 0.12 : 1, cursor: 'pointer' },
        markerEnd: arrow, ...(e.both ? { markerStart: { ...arrow, orient: 'auto-start-reverse' } } : {}) };
    });
  }, [doc, hidden, lit, routes]);

  // The details take a part of the screen: the whole diagram is fitted again, or, after the reader has zoomed, and on a phone, what was clicked is brought into view.
  const flow = useRef<ReactFlowInstance | null>(null);
  const area = useRef<HTMLDivElement>(null);
  const zoomed = useRef(false);
  const pickKey = pick ? `${pick.kind}:${pick.id}` : '';
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const f = flow.current, box = area.current?.getBoundingClientRect(), d = latest.current;
      if (!f || !box || !d) return;
      const narrow = box.width < 800;
      if (!zoomed.current && !(narrow && pickKey)) { void f.fitView({ padding: 0.03, duration: 200 }); return; }
      const [kind, id] = [pickKey.slice(0, 4), pickKey.slice(5)];
      const n = kind === 'node' ? d.nodes.find((x) => x.id === id) : undefined;
      const at = n ? [n.x + n.w / 2, n.y + n.h / 2] : kept.current.get(id)?.label;
      if (!at) return;
      const s = f.flowToScreenPosition({ x: at[0], y: at[1] });
      const seen = s.x > box.left + 60 && s.x < box.right - 60 && s.y > box.top + 40 && s.y < box.bottom - 40;
      if (!seen || (narrow && f.getZoom() < 0.5)) void f.setCenter(at[0], at[1], { zoom: Math.max(f.getZoom(), narrow ? 0.7 : 0), duration: 200 });
    }, 60);
    return () => window.clearTimeout(timer);
  }, [pickKey]);

  const patchNode = (id: string, v: Partial<DiagramNode>) => setDoc((d) => d && { ...d, nodes: d.nodes.map((n) => (n.id === id ? { ...n, ...v } : n)) });
  const patchEdge = (id: string, v: Partial<DiagramEdge>) => setDoc((d) => d && { ...d, edges: d.edges.map((e) => (e.id === id ? { ...e, ...v } : e)) });
  const onNodesChange = useCallback((changes: NodeChange[]) => {
    const moved = new Map(changes.flatMap((c) => (c.type === 'position' && c.position ? [[c.id, c.position] as const] : [])));
    if (moved.size) setDoc((d) => d && { ...d, nodes: d.nodes.map((n) => { const p = moved.get(n.id); return p ? { ...n, x: Math.round(p.x), y: Math.round(p.y) } : n; }) });
  }, []);
  const onConnect = (c: Connection) => {
    if (!doc || !doc.layers.length || c.source === c.target) return;
    const id = freshId('wire', doc.edges.map((e) => e.id));
    const layer = doc.layers.find((l) => !hidden.has(l.id)) ?? doc.layers[0];
    setDoc({ ...doc, edges: [...doc.edges, { id, from: c.source, to: c.target, fromPort: c.sourceHandle ?? 'r4', toPort: c.targetHandle ?? 'l4', layer: layer.id, label: '', status: 'open', params: [], open: [] }] });
    setPick({ kind: 'edge', id });
  };
  const addBlock = () => {
    if (!doc) return;
    const id = freshId('block', doc.nodes.map((n) => n.id));
    const box = area.current?.getBoundingClientRect();
    const c = box && flow.current ? flow.current.screenToFlowPosition({ x: box.left + box.width / 2, y: box.top + box.height / 2 }) : { x: 0, y: 0 };
    const x = Math.round(c.x - 95), y = Math.round(c.y - 32);
    setDoc({ ...doc, nodes: [...doc.nodes, { id, title: t('diagram.newBlock'), x, y, w: 190, h: 64, status: 'open', params: [], open: [] }] });
    setPick({ kind: 'node', id });
  };
  const remove = () => {
    if (!doc || !pick) return;
    setDoc(pick.kind === 'node' ? withoutNode(doc, pick.id) : { ...doc, edges: doc.edges.filter((e) => e.id !== pick.id) });
    setPick(null);
  };
  const store = async () => {
    if (!doc) return;
    setSaving(true); setError('');
    try { const d = parseDiagram(doc); await save(d); setStored(d); setDoc(d); setEditing(false); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setSaving(false); }
  };

  const node = pick?.kind === 'node' ? doc?.nodes.find((n) => n.id === pick.id) : undefined;
  const edge = pick?.kind === 'edge' ? doc?.edges.find((e) => e.id === pick.id) : undefined;
  const title = (id: string) => doc?.nodes.find((n) => n.id === id)?.title ?? id;
  const wires = node ? doc!.edges.filter((e) => e.from === node.id || e.to === node.id) : [];
  const item = node ?? edge;
  const patchItem = (v: Partial<DiagramNode> & Partial<DiagramEdge>) => { if (node) patchNode(node.id, v); else if (edge) patchEdge(edge.id, v); };
  const field = (label: string, value: string, onChange: (v: string) => void, multiline = false) =>
    <TextField size="small" fullWidth label={label} value={value} multiline={multiline} minRows={multiline ? 3 : undefined} onChange={(e) => onChange(e.target.value)} />;

  return <Box data-testid="project-diagram" sx={{ display: 'flex', flexDirection: 'column', width: '100%', height: '100%', minHeight: 0 }}>
    <Stack direction="row" sx={{ alignItems: 'center', gap: 1, px: 1.5, py: 0.75, borderBottom: '1px solid var(--line-soft)', flexWrap: 'wrap' }}>
      <Tooltip title={[name, doc?.note].filter(Boolean).join('. ')}><Typography sx={{ fontWeight: 700, fontSize: 15 }}>{doc ? `${doc.title}${doc.revision ? `, ${doc.revision}` : ''}` : name}</Typography></Tooltip>
      {doc?.layers.map((l) => { const on = !hidden.has(l.id); return <Chip key={l.id} size="small" clickable data-testid={`diagram-layer-${l.id}`} label={l.title} aria-pressed={on}
        onClick={() => setHidden((h) => { const n = new Set(h); if (on) n.add(l.id); else n.delete(l.id); return n; })}
        sx={{ fontWeight: 700, color: on ? '#fff' : l.color, ...(l.line && l.line !== 'solid' ? { borderStyle: `${l.line} !important` } : {}), bgcolor: on ? l.color : 'transparent', border: `1.5px solid ${l.color}`, '&:hover': { bgcolor: on ? l.color : 'transparent', opacity: 0.85 } }} />; })}
      {doc && STATUSES.map((s) => <Stack key={s} direction="row" sx={{ alignItems: 'center', gap: 0.5 }}><Box sx={{ width: 6, height: 16, bgcolor: STATUS_COLOR[s] }} /><Typography sx={{ fontSize: 12 }}>{t(`diagram.status.${s}`)}</Typography></Stack>)}
      <Stack direction="row" sx={{ ml: 'auto', alignItems: 'center', gap: 1 }}>
        {editing && <Button size="small" startIcon={<AddIcon />} onClick={addBlock}>{t('diagram.addBlock')}</Button>}
        {editing && <Button size="small" variant="contained" disabled={saving || !dirty} data-testid="diagram-save" onClick={() => void store()}>{t('diagram.save')}</Button>}
        {canEdit && doc && !editing && <Tooltip title={t('diagram.editTip')}><Button size="small" startIcon={<EditOutlinedIcon />} data-testid="diagram-edit" onClick={() => setEditing(true)}>{t('diagram.edit')}</Button></Tooltip>}
        {onClose && <IconButton size="small" aria-label={t('diagram.close')} onClick={close}><CloseIcon fontSize="small" /></IconButton>}
      </Stack>
    </Stack>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: { xs: 'column', md: 'row' } }}>
      <Box ref={area} sx={{ flex: 1, minWidth: 0, minHeight: 0, bgcolor: '#fff' }}>
        {!doc && !error && <Stack sx={{ height: '100%', alignItems: 'center', justifyContent: 'center' }}><CircularProgress size={28} /></Stack>}
        {doc && <ReactFlow nodes={nodes} edges={edges} nodeTypes={NODE_TYPES} edgeTypes={EDGE_TYPES} onInit={(f) => { flow.current = f; }} onMove={(e) => { if (e && e.type !== 'mousedown' && e.type !== 'mouseup') zoomed.current = true; }} onNodeDragStart={() => setDragging(true)} onNodeDragStop={() => setDragging(false)} colorMode="light" fitView fitViewOptions={{ padding: 0.03 }} minZoom={0.1} maxZoom={2.5} connectionMode={ConnectionMode.Loose}
          nodesConnectable={editing} deleteKeyCode={null} onNodesChange={onNodesChange} onConnect={onConnect} proOptions={{ hideAttribution: true }}
          onNodeClick={(_, n) => { if (n.type === 'block') setPick({ kind: 'node', id: n.id }); }} onEdgeClick={(_, e) => setPick({ kind: 'edge', id: e.id })} onPaneClick={() => setPick(null)}>
          <Background gap={24} color="#e2e8f0" /><Controls showInteractive={false} onZoomIn={() => { zoomed.current = true; }} onZoomOut={() => { zoomed.current = true; }} onFitView={() => { zoomed.current = false; }} />
        </ReactFlow>}
      </Box>
      {item && <Box data-testid="diagram-details" sx={{ width: { xs: '100%', md: 340 }, maxHeight: { xs: '45%', md: 'none' }, overflow: 'auto', boxSizing: 'border-box', flexShrink: 0, p: 1.5, borderLeft: '1px solid var(--line-soft)', overflowWrap: 'anywhere' }}>
        <Stack direction="row" sx={{ alignItems: 'flex-start', gap: 1, mb: 1 }}>
          <Typography sx={{ flex: 1, fontWeight: 700, fontSize: 15 }}>{node ? node.title : edge!.label || `${title(edge!.from)} - ${title(edge!.to)}`}</Typography>
          {editing && <Tooltip title={t('diagram.delete')}><IconButton size="small" color="error" aria-label={t('diagram.delete')} onClick={remove}><DeleteOutlineIcon fontSize="small" /></IconButton></Tooltip>}
          <IconButton size="small" aria-label={t('diagram.closeDetails')} onClick={() => setPick(null)}><CloseIcon fontSize="small" /></IconButton>
        </Stack>
        {editing ? <Stack sx={{ gap: 1.25 }}>
          {node && field(t('diagram.title'), node.title, (v) => patchNode(node.id, { title: v }))}
          {node && field(t('diagram.subtitle'), node.subtitle ?? '', (v) => patchNode(node.id, { subtitle: v }))}
          {edge && field(t('diagram.label'), edge.label, (v) => patchEdge(edge.id, { label: v }))}
          {edge && <TextField select size="small" label={t('diagram.layer')} value={edge.layer} onChange={(e) => patchEdge(edge.id, { layer: e.target.value })}>{doc!.layers.map((l) => <MenuItem key={l.id} value={l.id}>{l.title}</MenuItem>)}</TextField>}
          {edge && <TextField select size="small" label={t('diagram.direction')} value={edge.both ? 'both' : 'one'} onChange={(e) => patchEdge(edge.id, { both: e.target.value === 'both' })}>
            <MenuItem value="one">{t('diagram.oneWay')}</MenuItem><MenuItem value="both">{t('diagram.bothWays')}</MenuItem></TextField>}
          <TextField select size="small" label={t('diagram.statusLabel')} value={item.status} onChange={(e) => patchItem({ status: e.target.value as DiagramStatus })}>{STATUSES.map((s) => <MenuItem key={s} value={s}>{t(`diagram.status.${s}`)}</MenuItem>)}</TextField>
          <ParamsField key={item.id} label={t('diagram.params')} value={paramsToText(item.params)} onCommit={(v) => patchItem({ params: textToParams(v) })} />
          {field(t('diagram.note'), item.note ?? '', (v) => patchItem({ note: v }), true)}
          <ParamsField key={`${item.id}:open`} label={t('diagram.openPoints')} value={item.open.join('\n')} onCommit={(v) => patchItem({ open: v.split('\n').map((s) => s.trim()).filter(Boolean) })} />
        </Stack> : <>
          <Typography sx={{ fontSize: 13, fontWeight: 700, color: STATUS_COLOR[item.status], mb: 1 }}>{t(`diagram.status.${item.status}`)}</Typography>
          {edge && <Typography sx={{ fontSize: 13, mb: 1 }}>{`${title(edge.from)} ${edge.both ? '↔' : '→'} ${title(edge.to)}`}</Typography>}
          <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse', '& td': { fontSize: 13, py: 0.4, pr: 1, verticalAlign: 'top', borderBottom: '1px solid var(--line-soft)' }, '& td:first-of-type': { color: 'var(--text-2)', width: '42%' } }}>
            <tbody>{item.params.map(([k, v], i) => <tr key={i}><td>{k}</td><td>{v}</td></tr>)}</tbody></Box>
          {edge?.mismatch && <Alert severity="warning" sx={{ mt: 1, fontSize: 13 }}><b>{t('diagram.mismatch')}</b>{edge.mismatch.map((m, i) => <div key={i}>{m}</div>)}</Alert>}
          {item.note && <Typography sx={{ fontSize: 13, mt: 1, whiteSpace: 'pre-line' }}>{item.note}</Typography>}
          {item.open.length > 0 && <><Typography sx={{ fontSize: 13, fontWeight: 700, mt: 1.5 }}>{t('diagram.openPoints')}</Typography>
            <Box component="ul" sx={{ m: 0, pl: 2.5, fontSize: 13 }}>{item.open.map((o, i) => <li key={i}>{o}</li>)}</Box></>}
          {wires.length > 0 && <><Typography sx={{ fontSize: 13, fontWeight: 700, mt: 1.5 }}>{t('diagram.connections')}</Typography>
            {wires.map((w) => <Link key={w.id} component="button" type="button" onClick={() => setPick({ kind: 'edge', id: w.id })} sx={{ display: 'block', textAlign: 'left', fontSize: 13, py: 0.25 }}>
              {`${w.from === node!.id ? (w.both ? '↔' : '→') : (w.both ? '↔' : '←')} ${title(w.from === node!.id ? w.to : w.from)}: ${w.label}`}</Link>)}</>}
          {node?.project && <Link href={`/projects/${node.project}`} target="_blank" rel="noopener" sx={{ display: 'block', mt: 1.5, fontSize: 13 }}>{t('diagram.specification')}</Link>}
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
