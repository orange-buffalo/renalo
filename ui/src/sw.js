import { entryOptionPaths, storeEntryOptions } from "./api/entryOptions";
import { backendUnavailable, fetchWithDeadline } from "./api/reachability";

const shell = "renalo-shell-__SHELL_VERSION__";
const assets = ["__ASSET_LIST__"];
const preparing = new Map();
self.addEventListener("message", (event) => {
  if (
    event.origin !== self.location.origin ||
    event.data?.type !== "prepare-entry-options"
  )
    return;
  const { owner, token } = event.data;
  if (!owner || !token) return;
  if (!preparing.has(token)) {
    const prepare = Promise.all(
      entryOptionPaths.map(async (path) => {
        const response = await fetchWithDeadline(path, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
          credentials: "omit",
          redirect: "error",
        });
        if (!response.ok)
          throw new Error(`Entry options: ${path} returned ${response.status}`);
        const value = await response.json();
        if (!Array.isArray(value))
          throw new Error(`Invalid entry options: ${path}`);
        await storeEntryOptions(owner, path, value);
      }),
    )
      .catch((error) => console.warn("Could not prepare offline forms", error))
      .finally(() => preparing.delete(token));
    preparing.set(token, prepare);
  }
  event.waitUntil(preparing.get(token));
});
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(shell)
      .then((cache) =>
        cache.addAll([new Request("/", { cache: "reload" }), ...assets]),
      ),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) {
        if (
          name !== shell &&
          (name.startsWith("renalo-shell-") || name === "renalo-assets-v1")
        )
          await caches.delete(name);
      }
      await self.clients.claim();
    })(),
  );
});
self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (
    request.method !== "GET" ||
    url.origin !== self.location.origin ||
    url.pathname.startsWith("/api/")
  )
    return;
  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        let response;
        try {
          response = await fetchWithDeadline(request);
          if (!backendUnavailable(response.status)) return response;
        } catch (error) {
          if (!(error instanceof TypeError || error instanceof DOMException))
            throw error;
        }
        return (
          (await (await caches.open(shell)).match("/")) ??
          response ??
          Response.error()
        );
      })(),
    );
  } else if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches
        .open(shell)
        .then(async (cache) => (await cache.match(request)) || fetch(request)),
    );
  }
});
