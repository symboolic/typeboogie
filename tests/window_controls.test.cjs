const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../desktop/ui/window-controls.js'), 'utf8');

async function check(userAgent, native) {
  const nodes = Object.fromEntries(['window-controls', 'window-close', 'window-minimize'].map(id =>
    [id, {hidden: true, listeners: {}, addEventListener(event, callback) {this.listeners[event] = callback;}}]));
  const calls = [];
  const errors = [];
  const panel = {close: async () => calls.push('close'), minimize: async () => calls.push('minimize')};
  vm.runInNewContext(source, {
    window: {__TAURI__: native ? {window: {getCurrentWindow: () => panel}} : undefined},
    navigator: {userAgent}, document: {getElementById: id => nodes[id]},
    console: {error: (...args) => errors.push(args)},
  });
  if (!native || !userAgent.includes('Windows')) {
    assert.equal(nodes['window-controls'].hidden, true);
    assert.deepEqual(nodes['window-close'].listeners, {});
    return;
  }
  assert.equal(nodes['window-controls'].hidden, false);
  await nodes['window-minimize'].listeners.click();
  await nodes['window-close'].listeners.click();
  assert.deepEqual(calls, ['minimize', 'close']);
  panel.close = async () => {throw new Error('window unavailable');};
  await nodes['window-close'].listeners.click();
  assert.equal(errors.length, 1, 'native errors must not become unhandled rejections');
}
(async () => {
  await check('Mozilla/5.0 (Windows NT 10.0; Win64; x64)', true);
  await check('Mozilla/5.0 (Macintosh; Intel Mac OS X)', true);
  await check('Mozilla/5.0 (Windows NT 10.0)', false);
  console.log('PASS: native Windows controls minimize/close and handle errors; Mac and browser keep existing controls');
})().catch(error => {console.error(error); process.exitCode = 1;});
