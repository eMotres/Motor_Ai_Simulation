/** A project diagram as one SVG picture, drawn from the same rows and routes as the page: for "save as picture".  Pure: `node --test` imports
 *  this file. */
import { textWidth, titleWidth, wrapText } from './diagramLayout.ts';
import { KIND_ICON } from './kindIcons.ts';
import { wireLabel } from './projectDiagram.ts';
import type { DiagramLine, ProjectDiagram } from './projectDiagram.ts';
import { routePath } from './routeWires.ts';
import type { WireRoute } from './routeWires.ts';
import type { DiagramWords } from './diagramWords.ts';

export const STATUS_COLOR = { decided: '#15803d', open: '#b45309', gap: '#b91c1c' } as const;
export const DASH: Record<DiagramLine, string | undefined> = { solid: undefined, dashed: '12 6', dotted: '2 5' };
export const INK = '#111827', INK_2 = '#475569', LINE = '#cbd5e1', WARN = '#b91c1c';
const FONT = "Inter, Arial, 'Noto Sans SC', 'Microsoft YaHei', sans-serif";
const PAD = 40, TOP = 66;

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '');
/** One line that ends in dots where it is wider than its room. */
export function cut(s: string, width: number, size: number, bold = false): string {
  if (textWidth(s, size, bold) <= width) return s;
  let out = '';
  for (const c of s) { if (textWidth(`${out}${c}…`, size, bold) > width) break; out += c; }
  return `${out.trimEnd()}…`;
}

/** `d` is the drawing as shown (closed frames are blocks, every wire has its ports); `heading` stands above it. */
export function diagramSvg(d: ProjectDiagram, routes: ReadonlyMap<string, WireRoute>, words: DiagramWords, heading: { title: string; line?: string }): { svg: string; width: number; height: number } {
  const layers = new Map(d.layers.map((l) => [l.id, l])), wires = d.edges.filter((e) => routes.has(e.id)), used = d.layers.filter((l) => wires.some((e) => e.layer === l.id));
  const labels = wires.map((e) => `${e.mismatch?.length || e.issues?.length ? '⚠ ' : ''}${wireLabel(e)}`.trim());
  const xs = [...d.groups, ...d.nodes].flatMap((b) => [b.x, b.x + b.w]), ys = [...d.groups, ...d.nodes].flatMap((b) => [b.y, b.y + b.h]);
  wires.forEach((e, i) => { const r = routes.get(e.id)!; for (const [x, y] of r.points) { xs.push(x); ys.push(y); } const half = textWidth(labels[i], 11.5, true) / 2 + 6; xs.push(r.label[0] - half, r.label[0] + half); });
  const x0 = Math.min(0, ...xs), y0 = Math.min(0, ...ys), legend = used.map((l) => 46 + textWidth(l.title, 12, true) + 18);
  const width = Math.ceil(Math.max((xs.length ? Math.max(...xs) : 0) - x0, textWidth(heading.title, 20, true), textWidth(heading.line ?? '', 12), legend.reduce((a, b) => a + b, 0)) + 2 * PAD);
  const height = Math.ceil((ys.length ? Math.max(...ys) : 0) - y0 + TOP + PAD + 50);
  const out: string[] = [], text = (x: number, y: number, size: number, s: string, more = '') => out.push(`<text x="${x}" y="${y}" font-size="${size}" ${more}>${esc(s)}</text>`);
  out.push(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" font-family="${FONT}" fill="${INK}">`, `<rect width="${width}" height="${height}" fill="#ffffff"/>`, '<defs>');
  used.forEach((l) => out.push(`<marker id="m-${l.id}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="${l.color}"/></marker>`));
  out.push('</defs>');
  text(PAD, 34, 20, heading.title, 'font-weight="700"');
  if (heading.line) text(PAD, 52, 12, heading.line, `fill="${INK_2}"`);
  out.push(`<g transform="translate(${PAD - x0} ${TOP - y0})">`);
  for (const g of [...d.groups].sort((a, b) => b.w * b.h - a.w * a.h)) {
    out.push(`<rect x="${g.x}" y="${g.y}" width="${g.w}" height="${g.h}" rx="8" fill="#f1f5f9" fill-opacity="0.6" stroke="${LINE}" stroke-width="1.5"/>`);
    text(g.x + 11, g.y + 21, 15, cut(g.title, g.w - 22, 15, true), `font-weight="800" fill="${INK_2}"`);
  }
  for (const e of wires) {
    const l = layers.get(e.layer)!, dash = l.line ? DASH[l.line] : e.status === 'gap' ? '7 5' : undefined;
    out.push(`<path d="${routePath(routes.get(e.id)!.points)}" fill="none" stroke="${l.color}" stroke-width="${l.power ? 3 : 2}"${dash ? ` stroke-dasharray="${dash}"` : ''} marker-end="url(#m-${l.id})"${e.both ? ` marker-start="url(#m-${l.id})"` : ''}/>`);
  }
  for (const n of d.nodes) {
    const plain = !n.part && !n.role && !n.frame, gap = plain && n.status === 'gap';
    out.push(`<rect x="${n.x + 1}" y="${n.y + 1}" width="${n.w - 2}" height="${n.h - 2}" rx="4" fill="#ffffff" stroke="${gap ? STATUS_COLOR.gap : '#334155'}" stroke-width="2"${gap ? ' stroke-dasharray="7 4"' : ''}/>`,
      `<rect x="${n.x}" y="${n.y}" width="6" height="${n.h}" rx="2" fill="${plain ? STATUS_COLOR[n.status] : '#334155'}"/>`);
    if (n.frame) out.push(`<rect x="${n.x + 4}" y="${n.y + n.h + 2}" width="${n.w - 8}" height="3" rx="1.5" fill="${LINE}"/>`);
    const lines: [string, number, string, number][] = wrapText(n.title, titleWidth(n), 13, true).map((s) => [s, 13, 'font-weight="700"', 16]);
    const first = lines.length;
    if (n.stage) lines.push([cut(words.stage(n.stage), n.w - 24, 11.5), 11.5, `fill="${INK_2}"`, 15]);
    if (n.subtitle) for (const s of wrapText(n.subtitle, n.w - 24, 12)) lines.push([s, 12, `fill="${INK_2}"`, 15]);
    for (const f of n.facts ?? []) { const all = n.w - 24, value = cut(f.text, all - 34, 12); lines.push([`${cut(`${words.fact(f)}:`, all - 4 - textWidth(value, 12), 12)} ${value}`, 12, '', 16]); }   // the number is never the part that is cut
    let y = n.y + (n.h - lines.reduce((s, l) => s + l[3], 0)) / 2;
    const path = n.kind ? KIND_ICON[n.kind] : undefined;
    if (path) out.push(`<path transform="translate(${n.x + 13} ${y - 1}) scale(0.75)" d="${path}" fill="${INK_2}"/>`);
    lines.forEach(([s, size, more, step], i) => { y += step; text(n.x + 14 + (i < first && n.kind ? 22 : 0), y - 4, size, s, more); });
  }
  wires.forEach((e, i) => {
    if (!labels[i]) return;
    const [x, y] = routes.get(e.id)!.label, w = textWidth(labels[i], 11.5, true) + 6;
    out.push(`<rect x="${x - w / 2}" y="${y - 8}" width="${w}" height="16" fill="#ffffff"/>`);
    text(x, y + 4, 11.5, labels[i], `text-anchor="middle" font-weight="700" fill="${labels[i].startsWith('⚠') ? WARN : layers.get(e.layer)!.color}"`);
  });
  out.push('</g>');
  let x = PAD;
  used.forEach((l, i) => {
    const y = height - 28, dash = l.line ? DASH[l.line] : undefined;
    out.push(`<path d="M${x} ${y}h38" stroke="${l.color}" stroke-width="${l.power ? 3 : 2}"${dash ? ` stroke-dasharray="${dash}"` : ''}/>`);
    text(x + 46, y + 4, 12, l.title, `font-weight="700" fill="${l.color}"`); x += legend[i];
  });
  out.push('</svg>');
  return { svg: out.join('\n'), width, height };
}
