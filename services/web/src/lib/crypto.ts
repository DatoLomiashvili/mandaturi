// The user's signing key lives in this browser only.
// It is generated with WebCrypto as NON-EXTRACTABLE and kept in IndexedDB:
// page scripts can ask it to sign, but nobody (not even this code) can read it out.
// WebCrypto's ECDSA signature is raw r||s, which is exactly the JWS ES256 format.

export type PublicJwk = { kty: "EC"; crv: "P-256"; x: string; y: string };

const DB = "mandaturi";
const STORE = "keys";
const KEY_ID = "user-signing-key";

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idb<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest): Promise<T> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const req = fn(db.transaction(STORE, mode).objectStore(STORE));
    req.onsuccess = () => resolve(req.result as T);
    req.onerror = () => reject(req.error);
  });
}

export async function loadOrCreateKey(): Promise<CryptoKeyPair> {
  const existing = await idb<CryptoKeyPair | undefined>("readonly", (s) => s.get(KEY_ID));
  if (existing) return existing;
  const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
  await idb("readwrite", (s) => s.put(pair, KEY_ID));
  return pair;
}

export async function forgetKey(): Promise<void> {
  await idb("readwrite", (s) => s.delete(KEY_ID));
}

export async function publicJwk(pair: CryptoKeyPair): Promise<PublicJwk> {
  const jwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  return { kty: "EC", crv: "P-256", x: jwk.x!, y: jwk.y! };
}

const enc = new TextEncoder();

export function b64url(bytes: ArrayBuffer | Uint8Array): string {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let s = "";
  for (const b of arr) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// RFC 7638 thumbprint: the key id control uses for this key.
export async function thumbprint(jwk: PublicJwk): Promise<string> {
  const canonical = `{"crv":"${jwk.crv}","kty":"${jwk.kty}","x":"${jwk.x}","y":"${jwk.y}"}`;
  return b64url(await crypto.subtle.digest("SHA-256", enc.encode(canonical)));
}

export async function signJws(claims: object, typ: string, pair: CryptoKeyPair, kid: string): Promise<string> {
  const header = b64url(enc.encode(JSON.stringify({ alg: "ES256", typ, kid })));
  const payload = b64url(enc.encode(JSON.stringify(claims)));
  const input = `${header}.${payload}`;
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, pair.privateKey, enc.encode(input));
  return `${input}.${b64url(sig)}`;
}

export function randomId(prefix: string): string {
  const b = crypto.getRandomValues(new Uint8Array(6));
  return prefix + Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

export const nowSeconds = () => Math.floor(Date.now() / 1000);
