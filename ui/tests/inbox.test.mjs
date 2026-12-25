import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const read = name => readFileSync(new URL(`../templates/${name}.js`, import.meta.url), 'utf8');
const { model, view } = runInNewContext(`${read('inbox-model')}\n${read('inbox-template')}\n;({model: InboxView, view: InboxTemplate})`, { TextEncoder });
const row = (sender, source) => ({sender, source});
const text = value => ({type: 'text', value});

test('one header template preserves raw routing and composes translated passive metadata', () => {
  const m = Object.freeze({ sender:'alice@machine.work (Machine Label)', displaySender:'  Nice name ', receivedAt:127,
    origin:Object.freeze({device:'machine', space:'work', to:'@me'}), deliveryText:'preserve Alice’s raw delivery text' });
  const rendered = view.renderCardHeader(m, { stack:row, sender:text, metadata:text, formatTime:t => `t:${t}`,
    translate:key => ({'Machine':'机器','Space':'空间','Unknown sender':'未知'})[key] });
  assert.deepEqual(rendered, {sender:text('Nice name'), source:text('t:127 · 机器: machine · 空间: work')});
  assert.equal(m.sender, 'alice@machine.work (Machine Label)');
  assert.equal(m.deliveryText, 'preserve Alice’s raw delivery text');
  assert.equal(model.senderLabel({sender:'alice@example.test'}), 'alice@example.test');
  assert.equal(model.senderLabel({sender:m.sender, origin:m.origin}), 'alice');
  assert.equal(model.source({origin:{device:'relay'}}), null);
});

test('one sections template owns waiting order and bounded recent selection', () => {
  const msg = (seq, status) => Object.freeze({id:`m${seq}`, seq, status});
  const recent = Array.from({length: 40}, (_, n) => msg(n + 100, 'submitted'));
  const assigned = msg(3, 'pending'), sending = msg(1, 'submitting'), unaddressed = msg(2, 'pending');
  const snapshot = Object.freeze({messages:Object.freeze([assigned, ...recent, sending]), unaddressed:Object.freeze([unaddressed])});
  const pass = message => message;
  const opts = {section:(title, cards, controls) => ({title, cards, controls}), waitingCard:pass, recentCard:pass,
    empty:() => text('Empty'), betweenSections:text('host slot'), recentControls:older => ({older})};
  const compact = Array.from(view.renderInboxSections(snapshot, opts));
  const expanded = Array.from(view.renderInboxSections(snapshot, {...opts, showOlder:true}));
  assert.deepEqual(compact.map(n => n.title || n.value), ['Waiting · 3', 'host slot', 'Recent · 40']);
  assert.deepEqual(Array.from(compact[0].cards), [sending, unaddressed, assigned]);
  assert.equal(compact[0].cards[1], unaddressed);
  assert.deepEqual(Array.from(compact[2].cards), [recent[39],recent[38],recent[37]]);
  assert.equal(compact[2].controls.older, 27);
  assert.equal(expanded[2].cards.length, 30);
  assert.equal(expanded[2].cards[29], recent[10]);
  assert.deepEqual(Array.from(view.renderInboxSections({}, {...opts, betweenSections:null})).map(n => n.title), ['Waiting · 0']);
});

test('display name is counted after normalization in UTF-8 bytes', () => {
  assert.equal(model.validDisplayNameLength('界'.repeat(21) + 'x'), true);
  assert.equal(model.validDisplayNameLength('界'.repeat(22)), false);
  assert.equal(model.validDisplayNameLength('😀'.repeat(16)), true);
  assert.equal(model.validDisplayNameLength('😀'.repeat(16) + 'x'), false);
  assert.equal(model.normalizeDisplayName('  hi \t  there  '), 'hi there');
});
