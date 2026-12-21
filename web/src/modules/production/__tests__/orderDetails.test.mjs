import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(resolve(here, '../components/OrdersPanel.tsx'), 'utf8');
const file = ts.createSourceFile('OrdersPanel.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const jsx = [];
const visit = (node) => {
  if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) jsx.push(node);
  ts.forEachChild(node, visit);
};
visit(file);
const attrs = (node) => Object.fromEntries(node.attributes.properties.filter(ts.isJsxAttribute).map((a) => [a.name.text, a.initializer?.getText(file) ?? '']));
const jsxTags = (element) => [element, ...(element.children ?? []).flatMap((child) => ts.isJsxElement(child) ? jsxTags(child) : [])];
const evaluate = (expression, values) => {
  const compiled = ts.transpileModule(`function render(scope) { with (scope) { return (${expression}); } }`, {
    compilerOptions: { jsx: ts.JsxEmit.React, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const React = { createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }) };
  const scope = new Proxy({ React, ...values }, { has: () => true, get: (target, key) => target[key] });
  return Function(`${compiled}\nreturn render;`)()(scope);
};

test('order detail renders neither note field nor note Save button', () => {
  assert.doesNotMatch(source, /order-supplier-note|order-internal-note|orders\.supplierNote|orders\.notes/);
  assert.doesNotMatch(source, /supplier_note:\s*supplierNote|\{\s*notes\s*\}/);
  assert.equal(jsx.filter((node) => node.tagName.getText(file) === 'TextField' && /note/i.test(JSON.stringify(attrs(node)))).length, 0);
});

test('a selected order row renders the BOM part card below its table', () => {
  const row = jsx.find((node) => node.tagName.getText(file) === 'TableRow' && /order-line/.test(attrs(node)['data-testid'] ?? ''));
  assert.ok(row, 'order line row');
  let selected = 'p1';
  const click = evaluate(attrs(row).onClick.slice(1, -1), { gone: false, selectedId: selected, l: { part_id: 'p1' }, selectLine: (id) => { selected = id; } });
  click({ target: { closest: () => null } });
  assert.equal(selected, null, 'clicking the same row closes the card');
  selected = 'p1';
  click({ target: { closest: () => ({}) } });
  assert.equal(selected, 'p1', 'clicking a row control leaves the card selection alone');
  const switchRow = evaluate(attrs(row).onClick.slice(1, -1), { gone: false, selectedId: 'p1', l: { part_id: 'p2' }, selectLine: (id) => { selected = id; } });
  switchRow({ target: { closest: () => null } });
  assert.equal(selected, 'p2', 'clicking another row switches the card');
  assert.match(attrs(row).onKeyDown, /Enter/);
  const card = jsx.find((node) => node.tagName.getText(file) === 'PartDetailPanel');
  assert.ok(card, 'shared BOM part card');
  const part = { id: 'p2' };
  const readyCard = { parts: [part], costs: null, procurement: null, categories: null, documents: [], threads: [] };
  const partNode = evaluate(card.parent.parent.getText(file), { selectedPart: part, readyCard, Box: 'Box', PartDetailPanel: 'PartDetailPanel', Button: 'Button',
    cardCtx: {}, cardList: undefined, order: { motors: 2 }, costDraft: null, ctx: { role: 'viewer', canEdit: false, canOrder: false }, canEditPrices: () => false,
    refreshCard() {}, selectLine() {}, setCostDraft() {}, cardCostBusy: false, t: (key) => key });
  assert.equal(partNode.children[0].type, 'PartDetailPanel', 'selected part emits the shared part card');
  assert.equal(partNode.children[0].props.onCostChange, undefined, 'viewer gets no price edit callback');
  assert.equal(evaluate(card.parent.parent.getText(file), { selectedPart: null, readyCard }), null, 'closed row emits no card');
  const extraCard = jsx.find((node) => node.tagName.getText(file) === 'ExtraDetailPanel');
  assert.ok(extraCard, 'shared BOM extra card');
  const extra = { id: 'e1', currency: 'EUR' };
  const extraNode = evaluate(extraCard.parent.parent.getText(file), { selectedExtra: extra, Box: 'Box', ExtraDetailPanel: 'ExtraDetailPanel', selectLine() {} });
  assert.equal(extraNode.children[0].type, 'ExtraDetailPanel', 'mapped extra emits the shared extra card');
  assert.equal(evaluate(extraCard.parent.parent.getText(file), { selectedExtra: undefined }), undefined, 'unmatched extra emits no card');
  assert.match(source, /onCostChange=\{canEditPrices\(/, 'card price edits remain permission gated');
  assert.match(source, /costView !== 'none'/, 'extra cost data uses the server cost right');
});
