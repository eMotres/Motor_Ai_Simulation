/** JSON.parse keeps only the LAST of two equal keys, so a section written twice
 *  silently loses its first half and the page shows raw keys. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const root = new URL('../../locales/', import.meta.url);

/** Paths of keys repeated inside one object. */
function duplicates(text) {
  const out = [];
  const stack = [];
  const token = /"(?:[^"\\]|\\.)*"(\s*:)?|[{}[\]]/g;
  let pending = '';
  for (let m; (m = token.exec(text)); ) {
    const s = m[0];
    if (s === '{' || s === '[') { stack.push({ keys: new Set(), name: pending }); pending = ''; }
    else if (s === '}' || s === ']') stack.pop();
    else if (m[1]) {
      const key = JSON.parse(s.slice(0, s.length - m[1].length));
      const top = stack[stack.length - 1];
      if (top.keys.has(key)) out.push([...stack.map((x) => x.name).filter(Boolean), key].join('.'));
      top.keys.add(key);
      pending = key;
    } else pending = '';
  }
  return out;
}

test('the finder sees a repeated key and not the same key in two objects', () => {
  assert.deepEqual(duplicates('{"a":{"x":1},"b":{"x":"a: {"},"a":{"y":2}}'), ['a']);
  assert.deepEqual(duplicates('{"a":{"x":1,"x":2}}'), ['a.x']);
});

test('no locale file writes a key twice in one object', () => {
  for (const lang of fs.readdirSync(root)) {
    const dir = new URL(`${lang}/`, root);
    if (!fs.statSync(new URL(lang, root)).isDirectory()) continue;   // GLOSSARY.md stands beside the languages
    for (const file of fs.readdirSync(dir).filter((f) => f.endsWith('.json'))) {
      assert.deepEqual(duplicates(fs.readFileSync(new URL(file, dir), 'utf8')), [], `${lang}/${file}`);
    }
  }
});

test('the access line of a production and the share-link page both have their texts', () => {
  for (const lang of ['en', 'zh-CN']) {
    const { access } = JSON.parse(fs.readFileSync(new URL(`${lang}/production.json`, root), 'utf8'));
    for (const key of ['line', 'named', 'everyEngineer', 'manage', 'none', 'request', 'retry']) assert.ok(access[key], `${lang} access.${key}`);
  }
});
