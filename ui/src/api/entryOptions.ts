// Shared by the authenticated app and its service worker. Only these exact
// active-option lists may be prefetched; history and filtered lists stay online.
export const entryOptionPaths = [
  "/api/tracking/accounts",
  "/api/tracking/expense-categories",
  "/api/tracking/income-categories",
];

export function entryOptionsCache(owner: string) {
  return caches.open(`renalo-entry-options-v1:${owner}`);
}

export async function storeEntryOptions(
  owner: string,
  path: string,
  value: unknown,
) {
  const cache = await entryOptionsCache(owner);
  await cache.put(path, Response.json(value));
}
