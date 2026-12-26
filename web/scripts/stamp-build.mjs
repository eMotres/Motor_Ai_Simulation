// The build of the pages, written once and in two places: /build.json (what the server serves now) and a meta tag in every page shell
// (what a loaded page IS).  Until 2026-12-26 a page took the first build.json it read for its own build: an old page that the browser
// restored from its cache after a release believed it was the new one and never offered the new version.
// Run in the image build, after `npm run build`: node scripts/stamp-build.mjs <dist> <build id>; reads <dist>/.modules.json
// (scripts/module-fingerprints.mjs) and removes it.
import { existsSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

export const META = 'app-build';
const attr = (s) => s.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');

/** The shell with the tag as the first thing after <head>; a tag that is there already is replaced. */
export function stampHtml(html, info) {
  const bare = html.replace(new RegExp(`\\s*<meta name="${META}"[^>]*>`, 'g'), '');
  if (!/<head>/.test(bare)) throw new Error('no <head> in the page');
  return bare.replace('<head>', () => `<head>\n    <meta name="${META}" content="${attr(JSON.stringify(info))}" />`);
}

export function stampDist(dist, build) {
  const prints = join(dist, '.modules.json');
  const info = { build, modules: existsSync(prints) ? JSON.parse(readFileSync(prints, 'utf8')) : null };
  // a page shell is an .html that loads the app's bundle; any other .html in the dist stays as it is
  const shells = readdirSync(dist, { recursive: true }).map(String).filter((f) => f.endsWith('.html'))
    .filter((f) => /src="\/assets\/index-[^"]+\.js"/.test(readFileSync(join(dist, f), 'utf8')));
  if (!shells.length) throw new Error(`no page shell in ${dist}`);
  for (const f of shells) writeFileSync(join(dist, f), stampHtml(readFileSync(join(dist, f), 'utf8'), info));
  writeFileSync(join(dist, 'build.json'), JSON.stringify(info));
  rmSync(prints, { force: true });
  return shells;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [dist, build] = process.argv.slice(2);
  if (!dist || !build) { console.error('usage: stamp-build.mjs <dist> <build id>'); process.exit(2); }
  console.log(`build ${build} -> ${stampDist(dist, build).join(', ')}`);
}
