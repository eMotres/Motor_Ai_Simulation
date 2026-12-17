// The order quantity over the BOM: editors change it here (PATCH .../order-quantity); factory members read it as before.
import React, { useState } from 'react';
import { Box, Button, IconButton, TextField, Tooltip, Typography } from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import { useTranslation } from 'react-i18next';
import { productionApi } from '../api';
import { parseOrderQuantity } from '../orderQuantity';

const OrderQuantityEdit: React.FC<{ die: string; config: string; value: number; canEdit: boolean; onSaved: () => void }> =
  ({ die, config, value, canEdit, onSaved }) => {
    const { t } = useTranslation('production');
    const [text, setText] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const qty = text === null ? null : parseOrderQuantity(text);

    const save = async () => {
      if (qty === null) return;
      setBusy(true); setErr(null);
      try {
        await productionApi.setOrderQuantity(die, config, qty);
        setText(null);
        onSaved();
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      } finally { setBusy(false); }
    };

    if (text === null) {
      return (
        <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
          <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }} data-testid="order-qty-value">{t('col.orderQty')}: {value}</Typography>
          {canEdit && (
            <Tooltip title={t('orderQtyEdit.tip')}>
              <IconButton size="small" data-testid="order-qty-edit" aria-label={t('orderQtyEdit.edit')} onClick={() => setText(String(value))}>
                <EditIcon sx={{ fontSize: 14 }} />
              </IconButton>
            </Tooltip>
          )}
        </Box>
      );
    }
    return (
      <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}>
        <Tooltip title={t('orderQtyEdit.tip')}>
          <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('col.orderQty')}</Typography>
        </Tooltip>
        <TextField size="small" autoFocus value={text} onChange={(e) => setText(e.target.value)} disabled={busy}
          error={qty === null} inputProps={{ inputMode: 'numeric', 'data-testid': 'order-qty-input', style: { width: 70, fontSize: 12, padding: '3px 6px' } }}
          onKeyDown={(e) => { if (e.key === 'Enter') void save(); if (e.key === 'Escape') setText(null); }} />
        <Button size="small" variant="contained" disabled={busy || qty === null || qty === value} data-testid="order-qty-save"
          sx={{ textTransform: 'none', minWidth: 0 }} onClick={() => { void save(); }}>{t('orderQtyEdit.save')}</Button>
        <Button size="small" disabled={busy} sx={{ textTransform: 'none', minWidth: 0 }} onClick={() => { setText(null); setErr(null); }}>
          {t('orderQtyEdit.cancel')}
        </Button>
        {qty === null && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{t('orderQtyEdit.bad')}</Typography>}
        {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      </Box>
    );
  };

export default OrderQuantityEdit;
