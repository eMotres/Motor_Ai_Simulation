// The time histories of a flight run.  Shaded bands mark where a rotor sat at its torque limit (saturation).
import React, { useMemo } from 'react';
import { CartesianGrid, Legend, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip as RcTooltip, XAxis, YAxis } from 'recharts';
import { Box, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { saturationSpans } from './plain';
import type { FlightSeries } from './types';

const COLORS = ['#38bdf8', '#f59e0b', '#34d399', '#f472b6', '#a78bfa', '#fb7185', '#facc15', '#2dd4bf'];

type Row = Record<string, number | null>;
function perRotor(t: number[], v: (number | null)[][], key: string): Row[] {
  return t.map((x, i) => Object.fromEntries([['t', x], ...v[i].map((y, k) => [`${key}${k + 1}`, y] as [string, number | null])]));
}

const Chart: React.FC<{ title: string; data: Row[]; keys: string[]; unit: string; spans: [number, number][]; zero?: boolean }> = ({ title, data, keys, unit, spans, zero }) => (
  <Box sx={{ minWidth: 0 }}>
    <Typography sx={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-1)', mb: 0.5 }}>{title} <span style={{ color: 'var(--text-3)', fontWeight: 400 }}>{unit}</span></Typography>
    <div style={{ width: '100%', height: 190 }}>
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 4, right: 10, bottom: 2, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--line-soft)" />
          <XAxis dataKey="t" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 10 }} tickFormatter={(v: number) => v.toFixed(1)} />
          <YAxis tick={{ fontSize: 10 }} width={48} />
          {spans.map(([a, b], i) => <ReferenceArea key={i} x1={a} x2={b} fill="#ef4444" fillOpacity={0.15} stroke="none" />)}
          {zero && <ReferenceLine y={0} stroke="#ef4444" strokeDasharray="4 3" />}
          <RcTooltip formatter={(v: unknown) => (typeof v === 'number' ? v.toPrecision(4) : String(v))} labelFormatter={(v: unknown) => `${Number(v).toFixed(3)} s`}
            contentStyle={{ background: 'var(--panel)', border: '1px solid var(--line-soft)', fontSize: 11.5 }} />
          {keys.length > 1 && <Legend wrapperStyle={{ fontSize: 10.5 }} />}
          {keys.map((k, i) => <Line key={k} type="monotone" dataKey={k} connectNulls={false} stroke={COLORS[i % COLORS.length]} dot={false} strokeWidth={1.5} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer>
    </div>
  </Box>
);

const FlightCharts: React.FC<{ series: FlightSeries }> = ({ series: s }) => {
  const { t } = useTranslation('flight');
  const spans = useMemo(() => saturationSpans(s.t, s.torque_margin), [s]);
  const n = s.rpm[0]?.length ?? 0;
  const keysOf = (p: string) => Array.from({ length: n }, (_, k) => `${p}${k + 1}`);
  const att = useMemo(() => s.t.map((x, i) => ({ t: x, psi: s.psi[i], tilt: s.tilt_deg[i] })), [s]);
  const pos = useMemo(() => s.t.map((x, i) => ({ t: x, err: s.pos_err_m[i], z: s.x[i][2] })), [s]);
  const bus = useMemo(() => s.t.map((x, i) => ({ t: x, V: s.V_bus[i], I: s.I_bus_A[i] })), [s]);
  const rpm = useMemo(() => perRotor(s.t, s.rpm, 'm'), [s]);
  const cur = useMemo(() => perRotor(s.t, s.I_phase_A, 'i'), [s]);
  const mar = useMemo(() => perRotor(s.t, s.torque_margin, 'q'), [s]);
  return (
    <Box data-testid="flight-charts" sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 2 }}>
      <Chart title={t('chart.attitude')} unit="Ψ · °" data={att} keys={['psi', 'tilt']} spans={spans} />
      <Chart title={t('chart.position')} unit="m" data={pos} keys={['err', 'z']} spans={spans} />
      <Chart title={t('chart.rpm')} unit="rpm" data={rpm} keys={keysOf('m')} spans={spans} />
      <Chart title={t('chart.current')} unit="A" data={cur} keys={keysOf('i')} spans={spans} />
      <Chart title={t('chart.bus')} unit="V · A" data={bus} keys={['V', 'I']} spans={spans} />
      <Chart title={t('chart.margin')} unit="1 = free, 0 = at limit" data={mar} keys={keysOf('q')} spans={spans} zero />
    </Box>
  );
};

export default FlightCharts;
