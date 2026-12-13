// Naming a value by its content.
//
// `canonical` writes JSON with every object's keys in order, so two values
// with the same content have the same text whatever order their maps were
// built or serialised in. `sha256` is the Web Crypto digest, which a browser
// offers only in a secure context: https, or localhost.
//
// This file imports nothing.

export function canonical(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  const keys = Object.keys(value).filter((key) => value[key] !== undefined).sort();
  return `{${keys.map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`).join(",")}}`;
}

const hex = (buffer) => [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");

export async function sha256(data) {
  if (!globalThis.crypto?.subtle) {
    throw new Error("no Web Crypto here: a page needs https or localhost to hash anything");
  }
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  return hex(await crypto.subtle.digest("SHA-256", bytes));
}

export const contentHash = (value) => sha256(canonical(value));
