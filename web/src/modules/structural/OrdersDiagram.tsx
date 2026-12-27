/** The speed diagram of the engine orders: a plain SVG, no library.  Speed across, Hz up; orders are rays with "order n" at the end (a switched-off order thin
 *  and dashed, "(off)"), every mode is a line (a band from the soft to the stiff support), blocked speeds are shaded red, speeds that depend on the support
 *  are hatched amber, working speeds are vertical lines in the colour of their state.  The numbers come from `orders.ts`; the colours are the variables of
 *  the module, so it reads in the dark theme too.  On a phone the picture is drawn narrower, so its type stays about 11 px. */
import { useEffect, useId, useRef, useState } from 'react';
import { useTheme } from '@mui/material/styles';
import { PLOTS, plotModel, type PlotSize, type PlotText } from './orders';
import type { OrdersTable, SpeedState } from './types';

const BLUE = '#3b82f6';
/** Text and line colours of the five states; "close" is a dark yellow that reads on both the light and the dark page, unlike the orange of "support". */
export const STATE_COLOUR: Readonly<Record<'light' | 'dark', Record<SpeedState, string>>> = {
  light: { blocked: '#dc2626', support: '#d97706', close: '#854d0e', unknown: '#475569', clear: '#059669' },
  dark: { blocked: '#f87171', support: '#f59e0b', close: '#facc15', unknown: '#cbd5e1', clear: '#34d399' },
};
export const useStateColour = (): Record<SpeedState, string> => STATE_COLOUR[useTheme().palette.mode === 'dark' ? 'dark' : 'light'];

export interface DiagramLabels extends PlotText { rpm: string; hz: string; title: string }

export default function OrdersDiagram({ table, hz, soft, labels, size }: { table: OrdersTable; hz: readonly number[]; soft: readonly number[]; labels: DiagramLabels; size?: PlotSize }) {
  const box = useRef<HTMLDivElement>(null);
  const [measured, setMeasured] = useState<PlotSize>('wide');
  const C = useStateColour();
  const own = useId().replace(/[^a-zA-Z0-9]/g, '');                      // two diagrams on one page must not share a clip
  useEffect(() => {
    const el = box.current;
    if (!el || size || typeof ResizeObserver === 'undefined') return undefined;
    const look = () => setMeasured(el.clientWidth < 440 ? 'compact' : 'wide');
    look();
    const watch = new ResizeObserver(look);
    watch.observe(el);
    return () => watch.disconnect();
  }, [size]);
  const kind = size ?? measured, { width, height } = PLOTS[kind];
  const m = plotModel(table, hz, soft, kind, labels), f = m.frame, text = { fontSize: m.font, fill: 'var(--text-2)', fontFamily: 'inherit' } as const;
  return (
    <div ref={box} style={{ width: '100%' }}>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={labels.title} data-testid="orders-diagram" data-size={kind} style={{ display: 'block', maxWidth: kind === 'wide' ? 600 : 480, height: 'auto' }}>
        <defs>
          <clipPath id={`orders-clip-${own}`}><rect x={f.x} y={f.y} width={f.width} height={f.height} /></clipPath>
          <pattern id={`orders-hatch-${own}`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill={C.support} fillOpacity={0.08} /><line x1="0" y1="0" x2="0" y2="6" stroke={C.support} strokeWidth="2" strokeOpacity={0.55} />
          </pattern>
        </defs>
        <rect x={f.x} y={f.y} width={f.width} height={f.height} fill="none" stroke="var(--line)" />
        {m.yTicks.map((t) => <g key={`y${t.label}`}><line x1={f.x} x2={f.x + f.width} y1={t.at} y2={t.at} stroke="var(--line-soft)" /><text x={f.x - 5} y={t.at + 4} textAnchor="end" {...text}>{t.label}</text></g>)}
        {m.xTicks.map((t) => <g key={`x${t.label}`}><line x1={t.at} x2={t.at} y1={f.y + f.height} y2={f.y + f.height + 4} stroke="var(--line)" /><text x={t.at} y={f.y + f.height + 17} textAnchor="middle" {...text}>{t.label}</text></g>)}
        <g clipPath={`url(#orders-clip-${own})`}>
          {m.shades.map((b) => b.state === 'blocked'
            ? <rect key={`b${b.from}`} data-testid="orders-blocked" x={b.x} y={f.y} width={b.width} height={f.height} fill={C.blocked} fillOpacity={0.22} />
            : b.state === 'close'
              ? <rect key={`c${b.from}`} data-testid="orders-close" x={b.x} y={f.y} width={b.width} height={f.height} fill="#facc15" fillOpacity={0.3} />
              : b.state === 'unknown'
                ? <rect key={`u${b.from}`} data-testid="orders-unknown" x={b.x} y={f.y} width={b.width} height={f.height} fill={C.unknown} fillOpacity={0.16} />
              : <rect key={`s${b.from}`} data-testid="orders-support" x={b.x} y={f.y} width={b.width} height={f.height} fill={`url(#orders-hatch-${own})`} />)}
          {m.modes.map((q) => (
            <g key={`m${q.mode}`} data-testid="orders-mode">
              {q.ySoft !== null && <rect x={f.x} y={Math.min(q.y, q.ySoft)} width={f.width} height={Math.abs(q.ySoft - q.y)} fill={BLUE} fillOpacity={0.16} />}
              <line x1={f.x} x2={f.x + f.width} y1={q.y} y2={q.y} stroke={BLUE} strokeWidth={1.5} />
              {q.ySoft !== null && <line x1={f.x} x2={f.x + f.width} y1={q.ySoft} y2={q.ySoft} stroke={BLUE} strokeWidth={1.2} strokeDasharray="4 3" />}
            </g>
          ))}
          {m.rays.map((r) => <line key={`r${r.order}`} data-testid={r.off ? 'orders-ray-off' : 'orders-ray'} x1={r.x1} y1={r.y1} x2={r.x2} y2={r.y2} stroke={r.off ? 'var(--text-4)' : 'var(--text-2)'} strokeWidth={r.off ? 0.8 : 1.2} strokeDasharray={r.off ? '3 3' : undefined} />)}
          {m.working.map((w) => <line key={`w${w.rpm}`} data-testid={`orders-working-${w.state}`} x1={w.x} x2={w.x} y1={f.y} y2={f.y + f.height} stroke={C[w.state]} strokeWidth={2.2} />)}
        </g>
        {m.modes.map((q) => <text key={`t${q.mode}`} x={q.lx} y={q.ly} fill={BLUE} fontSize={m.font} fontWeight={600} paintOrder="stroke" stroke="var(--overlay)" strokeWidth={3}>{q.label}</text>)}
        {m.rays.map((r) => <text key={`n${r.order}`} data-testid="orders-ray-label" x={r.lx} y={r.ly} {...text} fillOpacity={r.off ? 0.7 : 1}>{r.label}</text>)}
        <text x={f.x + f.width} y={height - 2} textAnchor="end" {...text}>{labels.rpm}</text>
        <text x={4} y={f.y + 8} {...text}>{labels.hz}</text>
      </svg>
    </div>
  );
}
