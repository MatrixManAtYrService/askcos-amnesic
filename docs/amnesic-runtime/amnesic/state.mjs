// The state file: what a session holds, as something a person can download,
// send to someone and load back.
//
// Two decisions are fixed here because they are expensive to change later and
// cost nothing now.
//
// **A change is a row operation.** State is tables of rows by key, and the
// only way to change it is an upsert or a delete of one row, stamped with an
// operation id and a clock. Nothing consumes the stamps yet. They are what
// keeps an overlay over immutable data, a merge of two people's sessions and
// a sync protocol possible without rewriting what is saved.
//
// **The file says what it was made against.** A format version, the build,
// and for every dataset a content hash and a schema version. Loading refuses
// on a schema it does not know and does not guess; a dataset whose content
// differs is reported, because an answer computed from other data may still
// be worth looking at and must not be mistaken for a current one.
//
// This file imports nothing.

export const FORMAT = "amnesic-state";
export const VERSION = 1;

export class Unreadable extends Error {}

const rowKey = (table, key) => `${table}\u0000${key}`;

// `clock` starts above anything loaded; `newId` names an operation.
export function makeStore({ build = {}, datasets = {}, newId = () => crypto.randomUUID() } = {}) {
  const rows = new Map(); // rowKey -> the operation that last wrote it
  let clock = 0;
  const listeners = [];

  function apply(op) {
    if (op.op !== "upsert" && op.op !== "delete") throw new Unreadable(`no such operation as ${op.op}`);
    if (typeof op.table !== "string" || typeof op.key !== "string") {
      throw new Unreadable("an operation needs a table and a key, both text");
    }
    clock = Math.max(clock, op.clock ?? 0);
    const at = rowKey(op.table, op.key);
    const held = rows.get(at);
    // Last writer wins, by clock and then by id, so two stores that have seen
    // the same operations hold the same rows whatever order they arrived in.
    if (held && (held.clock > op.clock || (held.clock === op.clock && held.id >= op.id))) return false;
    rows.set(at, op);
    for (const listener of listeners) listener(op);
    return true;
  }

  const stamp = (op) => ({ id: newId(), clock: clock + 1, ...op });

  return {
    build,
    datasets,
    upsert: (table, key, value) => apply(stamp({ op: "upsert", table, key, value })),
    delete: (table, key) => apply(stamp({ op: "delete", table, key })),
    apply,
    // Forgetting is not deleting. A delete is an operation: it is saved, and
    // it wins over any earlier write of the row, here and in whatever store
    // the file is loaded into. Forgetting drops the row and every trace of
    // it from this store, as if it had never been asked, so a file that holds
    // the row brings it back. Returns whether there was anything to forget.
    forget(table, key) {
      const held = rows.get(rowKey(table, key));
      if (!held) return false;
      rows.delete(rowKey(table, key));
      for (const listener of listeners) listener({ op: "forget", table, key });
      return true;
    },
    get(table, key) {
      const held = rows.get(rowKey(table, key));
      return held && held.op === "upsert" ? held.value : undefined;
    },
    keys(table) {
      const found = [];
      for (const op of rows.values()) if (op.table === table && op.op === "upsert") found.push(op.key);
      return found.sort();
    },
    tables() {
      const found = new Set();
      for (const op of rows.values()) if (op.op === "upsert") found.add(op.table);
      return [...found].sort();
    },
    onChange: (listener) => listeners.push(listener),
    get clock() {
      return clock;
    },
    // The file. Deletions are kept: a file that forgot one could not tell a
    // store that still holds the row to drop it.
    save() {
      const ops = [...rows.values()].sort(
        (a, b) => a.clock - b.clock || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
      );
      return JSON.stringify({ format: FORMAT, version: VERSION, build, datasets, clock, ops });
    },
  };
}

// Read a file into a store. `expect.datasets` is what the reader has loaded:
// `{ name: { sha256, schema } }`. With no `expect`, nothing is compared, which
// is what a tool that only replays wants.
//
// Returns `{ store, stale }`: `stale` names the datasets whose content is not
// the reader's.
export function loadStore(text, { expect = null, newId } = {}) {
  let file;
  try {
    file = JSON.parse(text);
  } catch (error) {
    throw new Unreadable(`not a state file: ${error.message}`);
  }
  if (file?.format !== FORMAT) throw new Unreadable(`not a state file: its format is ${JSON.stringify(file?.format)}`);
  if (file.version !== VERSION) {
    throw new Unreadable(`a state file of version ${file.version}; this build reads version ${VERSION}`);
  }
  const stale = [];
  if (expect) {
    for (const [name, theirs] of Object.entries(file.datasets ?? {})) {
      const ours = expect.datasets?.[name];
      if (!ours) throw new Unreadable(`the file was made against ${name}, which is not loaded here`);
      if (ours.schema !== theirs.schema) {
        throw new Unreadable(`${name}: the file's schema is ${theirs.schema} and this build's is ${ours.schema}`);
      }
      if (ours.sha256 !== theirs.sha256) stale.push(name);
    }
  }
  const store = makeStore({ build: file.build ?? {}, datasets: file.datasets ?? {}, newId });
  for (const op of file.ops ?? []) store.apply(op);
  return { store, stale };
}
