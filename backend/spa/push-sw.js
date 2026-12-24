/* Loaded into the app's service worker (vite.config.ts › importScripts): the
   half of system notifications that runs with the app closed. The message is
   written by backend/apps/core/push.py: { id, title, body }. */

self.addEventListener("push", (event) => {
  let n = {};
  try {
    n = event.data ? event.data.json() : {};
  } catch {
    /* shown with the defaults below — a push must always show something */
  }
  event.waitUntil(
    self.registration
      .showNotification(n.title || "اعلان جدید", {
        body: n.body || "",
        icon: "android-chrome-192x192.png",
        badge: "notification-badge.png",
        dir: "rtl",
        lang: "fa",
        // The same notification never stacks up twice on one device.
        tag: n.id ? `n-${n.id}` : "test",
        renotify: true,
        data: { id: n.id || null },
      })
      // An open window counts it on its bell now, not at the next beat; and the
      // test button learns that it was really shown (usePush.ts › arrival).
      .then(windows)
      .then((all) => all.forEach((w) => w.postMessage({ type: "notification", id: n.id || null }))),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const id = event.notification.data && event.notification.data.id;
  const url = new URL(id ? `notification/${id}` : "", self.registration.scope).href;
  event.waitUntil(
    windows().then(async (all) => {
      // An open window is brought forward and moved in place, without a reload.
      const open = all.find((w) => w.focused) || all[0];
      if (!open) return self.clients.openWindow(url);
      if (id) open.postMessage({ type: "open-notification", id });
      return open.focus();
    }),
  );
});

function windows() {
  return self.clients.matchAll({ type: "window", includeUncontrolled: true });
}
