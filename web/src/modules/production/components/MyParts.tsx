/**
 * "My parts" (owner 2026-12-15, TASK_oem_category_scope_and_quotes PR B): for a factory member limited to part categories (a CNC supplier),
 * every production he is in with HIS parts - drawing number and revision, material, finish, quantity per motor and for the order, the
 * current files, his quote state - and "Download all" per production and across all of them.  Behind the NDA gate: a production whose
 * NDA step is not done shows which NDA applies and no part.  EN + 中文.
 */
import React, { useEffect, useState } from 'react';
import { Box, Button, Chip, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { downloadFile, downloadUrl, myPartsZipPath, productionApi } from '../api';
import type { Bilingual, MyPartsProduction, QuoteState } from '../types';
import { rememberQuotesTab, unpricedTotal } from '../supplierOrders';
import { useContentLang } from './BilingualText';

const CELL = { py: 0.5, px: 1, fontSize: 12.5, borderBottom: '1px solid var(--line-soft)', verticalAlign: 'top' } as const;
const STATE_COLOR: Record<QuoteState, string> = { not_quoted: '#9ca3af', quoted: '#16a34a', expired: '#d97706' };
const bi = (v: Bilingual | string | null | undefined, lang: 'en' | 'zh'): string =>
  v == null ? '' : typeof v === 'string' ? v : (lang === 'zh' ? v.zh || v.en : v.en || v.zh) ?? '';

const MyParts: React.FC<{ onOpen: (die: string, config: string) => void }> = ({ onOpen }) => {
  const { t } = useTranslation('production');
  const lang = useContentLang();
  const [rows, setRows] = useState<MyPartsProduction[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { productionApi.myParts().then(setRows).catch((e) => setErr(e instanceof Error ? e.message : String(e))); }, []);
  if (err) return <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>;
  if (!rows || rows.length === 0) return null;
  const fail = (e: unknown) => setErr(e instanceof Error ? e.message : String(e));
  return (
    <Box sx={{ mb: 2.5 }} data-testid="my-parts">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}>
        <Typography sx={{ fontSize: 15, fontWeight: 800, color: 'var(--text-0)' }}>{t('myParts.title')}</Typography>
        <HelpTip title={t('myParts.tip')} />
        <Box sx={{ flex: 1 }} />
        {rows.length > 1 && <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="my-parts-zip-all"
          onClick={() => void downloadUrl(myPartsZipPath(), 'my_parts.zip').catch(fail)}>{t('myParts.downloadAllProductions')}</Button>}
      </Box>
      {rows.map((p) => (
        <Box key={`${p.die}|${p.config}`} sx={{ mb: 1.5, p: 1, border: '1px solid var(--line-soft)', borderRadius: 1.5, bgcolor: 'var(--panel)' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5, flexWrap: 'wrap' }}>
            <Typography component="button" onClick={() => onOpen(p.die, p.config)}
              sx={{ fontSize: 13.5, fontWeight: 800, color: 'var(--accent, #2563eb)', bgcolor: 'transparent', border: 0, p: 0, cursor: 'pointer' }}>
              {bi(p.title, lang) || `${p.die} / ${p.config}`}
            </Typography>
            <Chip size="small" label={t('parts.revision', { rev: p.current_revision })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} />
            {!p.nda.ok && <Tooltip title={p.nda.message ?? ''}><Chip size="small" color="warning" label={t('myParts.ndaRequired')} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} /></Tooltip>}
            {unpricedTotal(p.orders) > 0 && (
              <Tooltip title={t('myParts.ordersWaitingTip')}>
                <Chip size="small" color="warning" clickable onClick={() => { rememberQuotesTab(p.die, p.config); onOpen(p.die, p.config); }} data-testid={`my-parts-orders-${p.config}`}
                  label={t('myParts.ordersWaiting', { count: unpricedTotal(p.orders) })} sx={{ height: 20, fontSize: 11, fontWeight: 700 }} />
              </Tooltip>
            )}
            <Box sx={{ flex: 1 }} />
            {p.nda.ok && (p.parts ?? []).length > 0 && <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid={`my-parts-zip-${p.config}`}
              onClick={() => void downloadUrl(myPartsZipPath(p.die, p.config), `${p.die}_${p.config}_parts.zip`).catch(fail)}>{t('myParts.downloadAll')}</Button>}
          </Box>
          {p.nda.ok && (
            <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead>
                <Box component="tr">
                  {(['part', 'material', 'finish', 'qty', 'files', 'quote'] as const).map((h) => (
                    <Box component="th" key={h} sx={{ ...CELL, textAlign: 'left', fontWeight: 700, color: 'var(--text-2)' }}>{t(`myParts.col.${h}`)}</Box>
                  ))}
                </Box>
              </thead>
              <tbody>
                {(p.parts ?? []).map((part) => (
                  <Box component="tr" key={part.id}>
                    <Box component="td" sx={{ ...CELL, fontWeight: 700, color: 'var(--text-0)' }}>{bi(part.name, lang)}{part.number ? ` · ${part.number}` : ''}{part.revision ? ` · ${part.revision}` : ''}</Box>
                    <Box component="td" sx={CELL}>{bi(part.material, lang)}</Box>
                    <Box component="td" sx={CELL}>{bi(part.finish, lang)}</Box>
                    <Box component="td" sx={{ ...CELL, whiteSpace: 'nowrap' }}>{part.qty_per_motor != null ? t('quotes.qtyLine', { per: part.qty_per_motor, total: part.order_total ?? 0 }) : ''}</Box>
                    <Box component="td" sx={CELL}>
                      {part.files.map((f) => (
                        <Button key={f.file_id} size="small" sx={{ textTransform: 'none', display: 'block', p: 0, minWidth: 0 }}
                          onClick={() => void downloadFile(p.die, p.config, f.file_id, f.name).catch(fail)}>{f.name}</Button>
                      ))}
                    </Box>
                    <Box component="td" sx={CELL}>
                      <Chip size="small" label={t(`quotes.state.${part.state}`)} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, color: STATE_COLOR[part.state], bgcolor: `${STATE_COLOR[part.state]}1f` }} />
                    </Box>
                  </Box>
                ))}
              </tbody>
            </Box>
          )}
        </Box>
      ))}
    </Box>
  );
};

export default MyParts;
