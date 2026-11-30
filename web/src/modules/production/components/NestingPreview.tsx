// The layout picture of one nesting group, in the order: a thumbnail, a click opens it large (the same rights as the package, the PNG that is in the ZIP).
import React, { useEffect, useState } from 'react';
import { Box, Dialog } from '@mui/material';
import { productionApi } from '../api';

const NestingPreview: React.FC<{ die: string; config: string; orderId: string; index: number; groupKey: string; label: string }> = ({ die, config, orderId, index, groupKey, label }) => {
  const [url, setUrl] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let made: string | null = null;
    let live = true;
    setUrl(null);
    productionApi.nestingPreview(die, config, orderId, index)
      .then((b) => { if (live) { made = URL.createObjectURL(b); setUrl(made); } })
      .catch(() => { /* no picture: the table says everything else */ });
    return () => { live = false; if (made) URL.revokeObjectURL(made); };
  }, [die, config, orderId, index, groupKey]);
  if (!url) return null;
  return (
    <>
      <Box component="img" src={url} alt={label} data-testid="nesting-preview" onClick={() => setOpen(true)}
        sx={{ height: 64, maxWidth: 160, objectFit: 'contain', bgcolor: '#fff', borderRadius: 0.5, cursor: 'zoom-in', display: 'block' }} />
      <Dialog open={open} onClose={() => setOpen(false)} maxWidth="xl">
        <Box component="img" src={url} alt={label} onClick={() => setOpen(false)} sx={{ maxWidth: '90vw', maxHeight: '90vh', objectFit: 'contain', bgcolor: '#fff', cursor: 'zoom-out' }} />
      </Dialog>
    </>
  );
};

export default NestingPreview;
