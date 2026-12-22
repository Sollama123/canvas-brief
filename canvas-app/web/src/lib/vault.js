// The web app's local vault: the whole database as one AES-256-GCM blob in
// IndexedDB. The key is a non-extractable WebCrypto key, so page script can
// use it but cannot read or copy its bytes, and it never leaves this browser.

const DB = 'canvas-app';
const STORE = 'vault';

function open() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => {
      req.result.onversionchange = () => req.result.close(); // let another tab erase
      resolve(req.result);
    };
    req.onerror = () => reject(req.error);
  });
}

/** Runs `run(store, result)` in one transaction and resolves with what it passed to `result`. */
async function tx(mode, run) {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const t = db.transaction(STORE, mode);
      let value;
      t.oncomplete = () => resolve(value);
      // A full disk aborts the transaction without an error event.
      t.onabort = t.onerror = () => reject(t.error ?? new Error('this browser refused to store it'));
      run(t.objectStore(STORE), (v) => { value = v; });
    });
  } finally {
    db.close();
  }
}

const get = (k) => tx('readonly', (s, result) => {
  const req = s.get(k);
  req.onsuccess = () => result(req.result);
});

let keyPromise;
/** The vault key. Two tabs opened at once must agree on it, so the check and the write share a transaction. */
function key() {
  keyPromise ??= (async () => {
    const fresh = (await get('key'))
      ?? await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    return tx('readwrite', (s, result) => {
      const req = s.get('key');
      req.onsuccess = () => {
        if (!req.result) s.put(fresh, 'key');
        result(req.result ?? fresh);
      };
    });
  })();
  keyPromise.catch(() => { keyPromise = undefined; }); // try again on the next save
  return keyPromise;
}

/** The decrypted database JSON, or null on first run. */
export async function load() {
  const sealed = await get('db');
  if (!sealed) return null;
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: sealed.iv }, await key(), sealed.ct);
  return new TextDecoder().decode(plain);
}

export async function save(json) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await key(), new TextEncoder().encode(json));
  await tx('readwrite', (s) => s.put({ v: 1, iv, ct }, 'db'));
}

/** Crypto-shred: drop the key and the ciphertext together. */
export async function wipe() {
  keyPromise = undefined;
  await tx('readwrite', (s) => s.clear());
}
