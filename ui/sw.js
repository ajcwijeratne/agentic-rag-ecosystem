/* Command Centre service worker.
   Network-first: always fetch live resources from the orchestrator, falling back
   to cache only when offline. Only res.ok responses are cached, API failures
   return 503 JSON, non-navigation asset failures return a network error, and
   only navigation requests fall back to the cached command_centre.html shell. */
const CACHE = "cc-shell-v15";
const SHELL = [
  "/app/command_centre.html",
  "/app/manifest.webmanifest",
  "/app/dist/command_centre.bundle.js",
  "/app/dist/command_centre.css",
  "/app/apex_voice.js",
  "/app/apex_outputs.js",
  "/app/icons/icon-192.png",
];

function isShellPath(pathname) {
  return SHELL.includes(pathname);
}

function isStaticAssetPath(pathname) {
  return pathname.startsWith("/app/") || /\.(?:js|css|png|svg|ico|webmanifest|map|woff2?)$/i.test(pathname);
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: "reload" }))))
      .catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  let url;
  try {
    url = new URL(req.url);
  } catch (e) {
    return;
  }
  if (url.origin !== self.location.origin) return;
  if (
    url.pathname === "/events/stream" ||
    (req.headers.get("accept") || "").includes("text/event-stream")
  ) {
    return;
  }

  const isNav = req.mode === "navigate";
  const isShell = isNav || isShellPath(url.pathname);
  const isApi = !isNav && !isStaticAssetPath(url.pathname);

  event.respondWith(
    fetch(isShell ? new Request(req.url, { cache: "reload" }) : req)
      .then((res) => {
        if (isShell && res.ok) {
          const copy = res.clone();
          const key = isShellPath(url.pathname) ? url.pathname : req;
          caches.open(CACHE).then((c) => c.put(key, copy)).catch(() => {});
        }
        return res;
      })
      .catch(async () => {
        if (isApi) {
          return new Response(JSON.stringify({ error: "offline" }), {
            status: 503,
            headers: { "Content-Type": "application/json" },
          });
        }
        const cached = await caches.match(req, { ignoreSearch: isShellPath(url.pathname) })
          || (isShellPath(url.pathname) ? await caches.match(url.pathname) : null);
        if (cached) return cached;
        if (isNav) {
          const shell = await caches.match("/app/command_centre.html");
          if (shell) return shell;
        }
        return Response.error();
      })
  );
});

/* Phone notifications (Phase 3, 26 Nov 2026): approvals waiting, failures,
   commitments due today. The server sends {title, body, url, tag, kind};
   tapping the notification opens or focuses the Command Centre at url. */
self.addEventListener("push", (event) => {
  let d = {};
  try { d = event.data ? event.data.json() : {}; } catch (e) { d = { body: event.data ? event.data.text() : "" }; }
  const title = d.title || "Command Centre";
  event.waitUntil(self.registration.showNotification(title, {
    body: d.body || "",
    tag: d.tag || d.kind || "cc",
    renotify: true,
    icon: "/app/icons/icon-192.png",
    badge: "/app/icons/icon-192.png",
    data: { url: d.url || "/app/command_centre.html" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL((event.notification.data && event.notification.data.url) || "/app/command_centre.html", self.location.origin);
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
      for (const w of wins) {
        if (w.url.startsWith(self.location.origin + "/app/")) {
          return w.navigate(target.href).then((n) => (n || w).focus()).catch(() => w.focus());
        }
      }
      return self.clients.openWindow(target.href);
    })
  );
});
