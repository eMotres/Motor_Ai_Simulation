import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const read = (name) => readFileSync(new URL(`../components/${name}`, import.meta.url), 'utf8');

test('beside the chat a PDF is drawn as pictures, elsewhere the viewer of the browser stays', () => {
  const preview = read('FilePreview.tsx');
  assert.match(preview, /isFramed\(\)\s*\?\s*<Suspense[\s\S]*?<PdfPages[\s\S]*?:\s*<Box component="iframe"/);
  assert.match(preview, /lazy\(\(\) => import\('\.\/PdfPages'\)\)/);
  assert.match(read('PdfPages.tsx'), /pdf\.worker\.min\.mjs\?worker/);
});
