// node --test: ONE input style (owner 2026-11-30).  The style lives in theme.ts (FIELD_STYLE + the MUI component overrides); a screen only sets a width.
// Fails when a TextField / Select / OutlinedInput / DecimalField in the production and admin modules, the tests module or the take screens restyles itself:
// another size or variant, or a font size / padding / height / line height on the field (sx, inputProps, InputProps, SelectProps).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

const ROOTS = ['src'];
const OPEN = /<(TextField|Select|DecimalField|OutlinedInput)\b/g;
// font size / padding / height / line height written on a field
const RESTYLE = /(fontSize|\bheight|minHeight|\bpadding|paddingTop|paddingBottom|\bpy|\bpt|\bpb|lineHeight)\s*:/;

function files(p) {
  const st = statSync(p);
  if (st.isFile()) return p.endsWith('.tsx') ? [p] : [];
  return readdirSync(p).flatMap((n) => (n === '__tests__' ? [] : files(join(p, n))));
}

/** The text of the opening tag that starts at `from` (balanced braces; a `>` inside braces or of `=>` does not end it). */
function tagAt(s, from) {
  let depth = 0;
  for (let i = from; i < s.length; i++) {
    const c = s[i];
    if (c === '{') depth++;
    else if (c === '}') depth--;
    else if (c === '>' && depth === 0 && s[i - 1] !== '=') return s.slice(from, i + 1);
  }
  return s.slice(from);
}

/** The attribute values written ON the tag itself (not on elements nested in an attribute, such as an adornment). */
function ownAttributes(tag, names) {
  const out = [];
  const re = new RegExp('\\b(' + names.join('|') + ')=\\{', 'g');
  let m;
  while ((m = re.exec(tag))) {
    let depthBefore = 0;
    for (const ch of tag.slice(0, m.index)) { if (ch === '{') depthBefore++; else if (ch === '}') depthBefore--; }
    if (depthBefore !== 0) continue;
    let depth = 1, i = m.index + m[0].length;
    while (i < tag.length && depth) { if (tag[i] === '{') depth++; else if (tag[i] === '}') depth--; i++; }
    out.push([m[1], tag.slice(m.index + m[0].length, i - 1)]);
  }
  return out;
}

/** An attribute may carry an element (an adornment with its own unit label): its styles are not the field's. */
function withoutNestedJsx(body) {
  let prev;
  let b = body;
  do { prev = b; b = b.replace(/<(\w+)\b[^<]*?(?:\/>|>[\s\S]*?<\/\1>)/g, ''); } while (b !== prev);
  return b;
}

test('the fields of the production, admin, tests and take screens use the one input style', () => {
  const problems = [];
  for (const root of ROOTS) {
    for (const f of files(root)) {
      const s = readFileSync(f, 'utf8');
      OPEN.lastIndex = 0;
      let m;
      while ((m = OPEN.exec(s))) {
        const tag = tagAt(s, m.index);
        const line = s.slice(0, m.index).split('\n').length;
        const where = `${f}:${line} <${m[1]}>`;
        if (/\bsize=(["{'])*\s*(medium|large)/.test(tag)) problems.push(`${where}: size other than the shared small`);
        if (/\bvariant=(["{'])*\s*(filled|standard)/.test(tag) && !/disableUnderline/.test(tag)) problems.push(`${where}: variant other than the shared outlined`);
        for (const [name, body] of ownAttributes(tag, ['sx', 'inputProps', 'InputProps', 'SelectProps', 'slotProps'])) {
          if (RESTYLE.test(withoutNestedJsx(body))) problems.push(`${where}: ${name} sets a font size / padding / height (the theme owns it)`);
        }
      }
    }
  }
  assert.deepEqual(problems, [], '\n' + problems.join('\n'));
});

test('the one style is defined once, in the theme, for text fields and selects', () => {
  const t = readFileSync('src/theme.ts', 'utf8');
  assert.match(t, /export const FIELD_STYLE/);
  for (const key of ['MuiOutlinedInput', 'MuiSelect', 'MuiInputLabel']) assert.ok(t.includes(key), key);
  assert.match(t, /fontSize: FIELD_STYLE\.fontSize/);
});
