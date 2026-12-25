/**
 * One order line on its own (owner 2026-12-15: «мне нужно отдельно чертежи и степ-файлы на эти позиции»): the part's name, revision and
 * quantities as ordered, its CURRENT drawing (PDF, with a preview) and STEP - one file per kind, by the same resolver as the Parts tab
 * (superseded files not shown) - and "Download this position" (a zip of this line only).  Read only: nothing of the order is changed and
 * nothing is sent to the supplier.  The access is the order page's own.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Box, Button, Chip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import BackToListButton from '../../../components/common/BackToListButton';
import { productionApi } from '../api';
import type { OrderLineFiles, ProdCtx } from '../types';
import { DocPreview } from './FilePreview';

const OrderLineView: React.FC<{ ctx: ProdCtx; orderId: string; orderNumber: string; partId: string; lang: 'en' | 'zh'; onBack: () => void }> = ({ ctx, orderId, orderNumber, partId, lang, onBack }) => {
  const { t } = useTranslation('production');
  const [line, setLine] = useState<OrderLineFiles | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const onError = useCallback((e: string) => setErr(e), []);
  useEffect(() => {
    let alive = true;
    setLine(null); setErr(null);
    productionApi.orderLine(ctx.die, ctx.config, orderId, partId).then((l) => { if (alive) setLine(l); })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : String(e)); });
    return () => { alive = false; };
  }, [ctx.die, ctx.config, orderId, partId]);
  const name = line ? line.name[lang] || line.name.en || line.name.zh || line.part_id : '';
  const pdf = line?.files.find((f) => f.kind === 'pdf');
  const step = line?.files.find((f) => f.kind === 'step');
  const board = line?.files.filter((f) => f.kind !== 'pdf' && f.kind !== 'step' && f.kind !== 'dxf') ?? [];      // the file set of a circuit board: every file with its role
  return (
    <Box data-testid="order-line-view" sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <BackToListButton testId="order-line-back" label={orderNumber || t('orders.all')} onClick={onBack} />
        {line && <Typography sx={{ fontSize: 15, fontWeight: 800 }}>{line.position}. {name}</Typography>}
        {line?.revision && <Chip size="small" label={t('parts.revision', { rev: line.revision })} sx={{ height: 18, fontSize: 10.5, fontWeight: 700 }} />}
        <Box sx={{ flex: 1 }} />
        {line && line.files.length > 0 && (
          <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} data-testid="order-line-zip"
            onClick={() => void productionApi.downloadOrderLineZip(ctx.die, ctx.config, orderId, partId, `${orderNumber || orderId.slice(-8)}_${line.position}_${name}.zip`).catch((e) => setErr(e instanceof Error ? e.message : String(e)))}>
            {t('orders.lineZip')}
          </Button>
        )}
      </Box>
      {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      {!line && !err && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('loading')}</Typography>}
      {line && (
        <>
          <Typography sx={{ fontSize: 13 }} data-testid="order-line-qty">
            {t('orders.lineQty', { per: line.qty_per_motor, motors: line.motors, spares: line.spares, total: line.qty })}
          </Typography>
          {line.files.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('orders.lineNoFiles')}</Typography>}
          {board.map((f) => (
            <Box key={f.file_id} data-testid="order-line-board-file" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
              <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{t(`boards.role.${f.kind}`)}</Typography>
              <DocPreview ctx={ctx} doc={f} onError={onError} />
            </Box>
          ))}
          {step && <DocPreview ctx={ctx} doc={step} onError={onError} />}
          {pdf && <DocPreview ctx={ctx} doc={pdf} onError={onError} />}
        </>
      )}
    </Box>
  );
};

export default OrderLineView;
