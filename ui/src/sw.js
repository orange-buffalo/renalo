const shell = "renalo-shell-__SHELL_VERSION__";
const assets = ["__ASSET_LIST__"];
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
      fetch(request).catch(() =>
        caches.open(shell).then((cache) => cache.match("/")),
      ),
    );
  } else if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches
        .open(shell)
        .then(async (cache) => (await cache.match(request)) || fetch(request)),
    );
  }
});
