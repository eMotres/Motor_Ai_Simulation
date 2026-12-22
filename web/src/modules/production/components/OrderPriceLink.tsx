/** The order that holds a BOM price (owner 2026-12-22): once it is placed the price is changed only there, so the locked field links to it. */
import React from 'react';
import { Button, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';
import type { CostRow } from '../types';

const OrderPriceLink: React.FC<{ lock: NonNullable<CostRow['order_lock']>; onOpen?: (orderId: string) => void }> = ({ lock, onOpen }) => {
  const { t } = useTranslation('production');
  return (
    <Tooltip title={t('prices.locked', { number: lock.number })}><span>
      <Button size="small" data-testid="price-order" disabled={!onOpen} sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, py: 0, px: 0.5 }}
        onClick={(e) => { e.stopPropagation(); onOpen?.(lock.id); }}>{lock.number}</Button>
    </span></Tooltip>
  );
};

export default OrderPriceLink;
