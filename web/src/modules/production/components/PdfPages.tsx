/**
 * The pages of a PDF drawn as pictures.  The browser's own PDF viewer does not open inside a window with limits, and the page beside the
 * chat is such a window: a drawing showed an empty grey field there (owner 2026-12-31).  Loaded only where it is needed.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Box, Typography } from '@mui/material';
import { getDocument, PDFWorker } from 'pdfjs-dist/legacy/build/pdf.mjs';
import PdfWorker from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?worker';

const PdfPages: React.FC<{ url: string; title: string; onError: (e: string) => void }> = ({ url, title, onError }) => {
  const box = useRef<HTMLDivElement | null>(null);
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    const host = box.current;
    if (!host) return undefined;
    let dead = false;
    const port = new PdfWorker();
    const worker = PDFWorker.create({ port });
    const stop = new Set<() => void>();
    void (async () => {
      const data = new Uint8Array(await (await fetch(url)).arrayBuffer());
      if (dead) return;
      const task = getDocument({ data, worker });
      stop.add(() => { void task.destroy(); });
      const pdf = await task.promise;
      const width = Math.max(280, host.clientWidth);
      // Sharp enough to read a dimension, without filling the memory of a phone.
      const sharp = Math.min(3, Math.max(2, window.devicePixelRatio || 1));
      for (let n = 1; n <= pdf.numPages && !dead; n += 1) {
        const page = await pdf.getPage(n);
        const own = page.getViewport({ scale: 1 });
        const viewport = page.getViewport({ scale: (Math.min(width, 1400) * sharp) / own.width });
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(viewport.width); canvas.height = Math.round(viewport.height);
        canvas.style.cssText = 'display:block;width:100%;height:auto;margin-bottom:6px;background:#fff';
        canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', `${title}, ${n} / ${pdf.numPages}`);
        await page.render({ canvas, viewport }).promise;
        if (dead) return;
        host.append(canvas); page.cleanup();
        if (n === 1) setDrawn(true);
      }
    })().catch((e) => { if (!dead) onError(String(e)); });
    return () => { dead = true; stop.forEach((end) => end()); worker.destroy(); port.terminate(); host.replaceChildren(); setDrawn(false); };
  }, [url, title, onError]);
  return (
    <Box data-testid="pdf-pages" sx={{ height: { xs: 360, md: 560 }, overflow: 'auto', bgcolor: 'var(--panel-2)' }}>
      {!drawn && <Typography sx={{ fontSize: 11, color: 'var(--text-4)', p: 1.5 }}>…</Typography>}
      <div ref={box} />
    </Box>
  );
};

export default PdfPages;
