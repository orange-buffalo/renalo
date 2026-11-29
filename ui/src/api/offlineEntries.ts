import { ApiError, apiStreamingRequest, entryOwner } from "./client";
import { isOffline, NetworkUnavailable } from "./connectivity";
import {
  entryOptionPaths,
  entryOptionsCache,
  storeEntryOptions,
} from "./entryOptions";

// One storage record per save: a second tab cannot replace a first tab's
// queue. Web Locks serialize delivery; the DB receipt covers lost responses.
const prefix = "renalo.entry-outbox.v1:";
const changeEvent = "renalo:outbox";
type EntryWrite = {
  owner: string;
  id: string;
  path: string;
  method: "POST" | "PATCH";
  body: string;
  sequence: number;
  rejected?: number;
};
const key = (item: EntryWrite) => `${prefix}${item.owner}:${item.id}`;

export function pendingEntries(owner = entryOwner()): EntryWrite[] {
  if (!owner) return [];
  return Object.keys(localStorage)
    .filter((k) => k.startsWith(`${prefix}${owner}:`))
    .map((k) => localStorage.getItem(k))
    .filter((v): v is string => v !== null)
    .map((v) => JSON.parse(v) as EntryWrite)
    .sort((a, b) => a.sequence - b.sequence);
}

function notify() {
  window.dispatchEvent(new Event(changeEvent));
}
export function onQueueChange(fn: () => void) {
  const external = (event: StorageEvent) => {
    if (!event.key || event.key.startsWith(prefix)) fn();
  };
  window.addEventListener(changeEvent, fn);
  window.addEventListener("storage", external);
  return () => {
    window.removeEventListener(changeEvent, fn);
    window.removeEventListener("storage", external);
  };
}
export function discardRejected(item: EntryWrite) {
  if (item.rejected && item.owner === entryOwner()) {
    localStorage.removeItem(key(item));
    notify();
  }
}

async function deliver(item: EntryWrite) {
  if (item.owner !== entryOwner()) throw new Error("Account changed");
  await apiStreamingRequest(item.path, {
    method: item.method,
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": `${item.owner}:${item.id}`,
    },
    body: item.body,
  });
}

async function drain(owner: string, submitted?: EntryWrite) {
  for (const item of pendingEntries(owner)) {
    if (item.rejected || isOffline() || owner !== entryOwner()) break;
    try {
      await deliver(item);
    } catch (error) {
      if (error instanceof NetworkUnavailable) break;
      if (!(error instanceof ApiError)) throw error;
      if (
        owner !== entryOwner() ||
        error.status === 401 ||
        error.status === 408 ||
        error.status === 429 ||
        error.status >= 500
      )
        break;
      if (item.id === submitted?.id) {
        localStorage.removeItem(key(item));
        notify();
        throw error;
      }
      localStorage.setItem(
        key(item),
        JSON.stringify({ ...item, rejected: error.status }),
      );
      notify();
      break;
    }
    localStorage.removeItem(key(item));
    notify();
  }
}

export async function syncPendingEntries() {
  const owner = entryOwner();
  if (!owner || isOffline() || !pendingEntries(owner).length) return;
  return navigator.locks.request(`${prefix}${owner}`, async () => {
    const before = pendingEntries(owner).length;
    await drain(owner);
    return pendingEntries(owner).length < before;
  });
}

export async function saveEntry(
  path: string,
  method: EntryWrite["method"],
  payload: unknown,
) {
  const owner = entryOwner();
  const body = JSON.stringify(payload);
  if (!owner || !navigator.locks) {
    await apiStreamingRequest(path, {
      method,
      body,
      headers: { "Content-Type": "application/json" },
    });
    return false;
  }
  return navigator.locks.request(`${prefix}${owner}`, async () => {
    const last = pendingEntries(owner).at(-1);
    const item: EntryWrite = {
      owner,
      path,
      method,
      body,
      id: crypto.randomUUID(),
      sequence: Math.max(Date.now(), (last?.sequence ?? 0) + 1),
    };
    localStorage.setItem(key(item), JSON.stringify(item));
    notify();
    await drain(owner, item);
    return localStorage.getItem(key(item)) !== null;
  });
}

// Only form options and the most recently opened edit per entry type are
// retained. Lists, search results and arbitrary API responses stay online.
export async function formInput<T>(
  slot: string,
  path: string,
  load: () => Promise<T>,
) {
  const owner = entryOwner();
  if (!owner) return load();
  const storageKey = `renalo.entry-input.v1:${owner}:${slot}`;
  const usesWorkerCache = entryOptionPaths.includes(path) && "caches" in window;
  try {
    if (isOffline()) throw new NetworkUnavailable();
    const value = await load();
    if (entryOwner() !== owner) throw new Error("Account changed");
    try {
      if (usesWorkerCache) await storeEntryOptions(owner, path, value);
      else localStorage.setItem(storageKey, JSON.stringify({ path, value }));
    } catch (error) {
      console.warn("Could not cache offline form options", error);
    }
    return value;
  } catch (error) {
    if (error instanceof NetworkUnavailable && entryOwner() === owner) {
      if (usesWorkerCache) {
        const cached = await (await entryOptionsCache(owner)).match(path);
        if (cached) return (await cached.json()) as T;
      }
      const cached = JSON.parse(localStorage.getItem(storageKey) ?? "null");
      if (cached?.path === path) return cached.value as T;
    }
    throw error;
  }
}
