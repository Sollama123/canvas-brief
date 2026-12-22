import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

// Just enough IndexedDB for the vault: one store, requests answered in order, a full-disk switch.
let data, full;
const later = (f) => setTimeout(f);
globalThis.indexedDB = {
  open() {
    const req = {};
    later(() => { req.result = db; req.onsuccess(); });
    return req;
  },
};
const db = {
  close() {},
  transaction() {
    const t = { error: null, writes: [] };
    let pending = 0;
    const done = () => {
      if (full && t.writes.length) return t.onabort();
      t.writes.forEach((w) => w());
      t.oncomplete();
    };
    const step = () => later(() => (pending ? step() : done()));
    t.objectStore = () => ({
      get(k) {
        const req = {};
        pending++;
        later(() => { req.result = data.get(k); req.onsuccess(); pending--; });
        return req;
      },
      put(v, k) { t.writes.push(() => data.set(k, v)); },
      clear() { t.writes.push(() => data.clear()); },
    });
    step();
    return t;
  },
};
const fresh = () => import(`./vault.js?${Math.random()}`); // a new module is a new tab

beforeEach(() => { data = new Map(); full = false; });

test('what is saved is sealed, and another tab can read it', async () => {
  const a = await fresh();
  assert.equal(await a.load(), null);
  await a.save('{"secret":"essay"}');
  assert.ok(!new TextDecoder('latin1').decode(data.get('db').ct).includes('essay'));
  assert.equal(await (await fresh()).load(), '{"secret":"essay"}');
  await a.wipe();
  assert.equal(data.size, 0);
});

test('a full disk is an error, not silence', async () => {
  const a = await fresh();
  await a.save('1');
  full = true;
  await assert.rejects(a.save('2'), /refused to store/);
  full = false;
  assert.equal(await a.load(), '1');
});

test('an existing key is never replaced', async () => {
  const a = await fresh();
  await a.save('mine');
  const key = data.get('key');
  const b = await fresh();
  await b.save('theirs');
  assert.equal(data.get('key'), key);
  assert.equal(await a.load(), 'theirs');
});
