// Remembered tracks: each song or video opened is kept in this browser's own storage (IndexedDB, which every
// browser has: Chrome, Edge, Firefox, Safari), with its split parts, so it reopens with one click after the
// browser is shut, already split, as the desktop app does. Nothing leaves the computer.
//
// Stores: "tracks" {id, name, type, size, added, opened, partsBytes} + "files" {id, blob}
//         + "parts" {id, from, to, names, data: {name: ArrayBuffer of 16-bit samples}}
//         + "notes" {id, version, notes: Float32Array of [start, end, midi, confidence] in a row}

const DB = "slowdreamer-library", VERSION = 3;
let dbPromise = null;

function db() {
  if (!dbPromise) {
    dbPromise = new Promise((resolve, reject) => {
      const request = indexedDB.open(DB, VERSION);
      request.onupgradeneeded = () => {
        const d = request.result;
        for (const name of ["tracks", "files", "parts", "notes", "beat"]) if (!d.objectStoreNames.contains(name)) d.createObjectStore(name, { keyPath: "id" });
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }
  return dbPromise;
}

function run(stores, mode, work) {
  return db().then((d) => new Promise((resolve, reject) => {
    const tx = d.transaction(stores, mode);
    let result;
    Promise.resolve(work(...stores.map((s) => tx.objectStore(s)))).then((r) => { result = r; });
    tx.oncomplete = () => resolve(result);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error("Storage refused"));
  }));
}

const ask = (request) => new Promise((resolve, reject) => { request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); });

export function trackId(file) {
  return `${file.name}|${file.size}|${file.lastModified || 0}`;
}

export async function list() {
  const tracks = await run(["tracks"], "readonly", (t) => ask(t.getAll()));
  return tracks.sort((a, b) => b.opened - a.opened);
}

export async function remember(file) {
  const id = trackId(file);
  const now = Date.now();
  const existing = await run(["tracks"], "readonly", (t) => ask(t.get(id)));
  if (existing) {
    await run(["tracks"], "readwrite", (t) => t.put({ ...existing, opened: now }));
    return id;
  }
  // Ask the browser not to clear this storage when space runs low (Firefox may ask the player once).
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
  await run(["tracks", "files"], "readwrite", (t, f) => {
    f.put({ id, blob: file });
    t.put({ id, name: file.name, type: file.type, size: file.size, lastModified: file.lastModified || 0, added: now, opened: now, partsBytes: 0 });
  });
  return id;
}

export async function open(id) {
  const [meta, stored] = await Promise.all([
    run(["tracks"], "readonly", (t) => ask(t.get(id))),
    run(["files"], "readonly", (f) => ask(f.get(id))),
  ]);
  if (!meta || !stored) return null;
  return new File([stored.blob], meta.name, { type: meta.type, lastModified: meta.lastModified });
}

export async function forget(id) {
  await run(["tracks", "files", "parts", "notes", "beat"], "readwrite", (t, f, p, n, b) => { t.delete(id); f.delete(id); p.delete(id); n.delete(id); n.delete("drums|" + id); b.delete(id); });
}

// Parts are kept as 16-bit samples (half the room; far below anything audible for practice).
export async function saveParts(id, parts, from, to) {
  const data = {};
  let bytes = 0;
  for (const [name, samples] of Object.entries(parts)) {
    const out = new Int16Array(samples.length);
    for (let i = 0; i < samples.length; i++) out[i] = Math.max(-32767, Math.min(32767, Math.round(samples[i] * 32767)));
    data[name] = out.buffer;
    bytes += out.byteLength;
  }
  await run(["parts", "tracks"], "readwrite", async (p, t) => {
    p.put({ id, from, to, names: Object.keys(parts), data });
    const meta = await ask(t.get(id));
    if (meta) t.put({ ...meta, partsBytes: bytes });
  });
}

export async function loadParts(id) {
  const stored = await run(["parts"], "readonly", (p) => ask(p.get(id)));
  if (!stored) return null;
  const parts = {};
  for (const [name, buffer] of Object.entries(stored.data)) {
    const ints = new Int16Array(buffer), out = new Float32Array(ints.length);
    for (let i = 0; i < ints.length; i++) out[i] = ints[i] / 32767;
    parts[name] = out;
  }
  return { parts, from: stored.from, to: stored.to };
}

export async function forgetParts(id) {
  await run(["parts", "tracks"], "readwrite", async (p, t) => {
    p.delete(id);
    const meta = await ask(t.get(id));
    if (meta) t.put({ ...meta, partsBytes: 0 });
  });
}

export async function usage() {
  if (!navigator.storage || !navigator.storage.estimate) return null;
  return navigator.storage.estimate();
}

// The notes found in a track (the note finder's answer, as the desktop keeps it in its cache).
export const NOTES_VERSION = 1;
export async function saveNotes(id, notes) {
  const flat = new Float32Array(notes.length * 4);
  notes.forEach((n, i) => flat.set(n.slice(0, 4), i * 4));
  await run(["notes"], "readwrite", (n) => n.put({ id, version: NOTES_VERSION, notes: flat }));
}

export async function loadNotes(id) {
  const kept = await run(["notes"], "readonly", (n) => ask(n.get(id)));
  if (!kept || kept.version !== NOTES_VERSION) return null;
  const out = [];
  for (let i = 0; i < kept.notes.length; i += 4) out.push([kept.notes[i], kept.notes[i + 1], kept.notes[i + 2], kept.notes[i + 3]]);
  return out;
}

// The drum hits found in a track: [{time, drum, strength}], kept beside the notes
export async function saveDrums(id, hits) {
  await run(["notes"], "readwrite", (n) => n.put({ id: "drums|" + id, version: 1, hits }));
}
export async function loadDrums(id) {
  const kept = await run(["notes"], "readonly", (n) => ask(n.get("drums|" + id)));
  return kept && kept.version === 1 ? kept.hits : null;
}

// What the beat network heard in a track (beat and beat-1 likelihoods, 50 a second), kept so corrections and
// time signature changes are followed again in a moment, as the desktop keeps them (cache key beatnet1).
export async function saveHeard(id, beat, down) {
  await run(["beat"], "readwrite", (b) => b.put({ id, version: 1, beat, down }));
}

export async function loadHeard(id) {
  const kept = await run(["beat"], "readonly", (b) => ask(b.get(id)));
  return kept && kept.version === 1 ? kept : null;
}
