/**
 * The three facts the app needs to know about being an installed app.
 *
 * They arrive from three unrelated browser APIs, at three unrelated moments,
 * and every one of them is easy to get subtly wrong — so they are read once
 * here, as a module-level singleton, and shared. A component that calls this
 * twice gets the same state, not a second `beforeinstallprompt` listener.
 *
 *   needsUpdate — only ever true for a moment inside refresh(): every new
 *                 release is taken quietly (see activateQuietly)
 *   canInstall  — the browser has offered us the install prompt to fire
 *   online      — whether the numbers on screen can still be refreshed
 */
import { readonly, ref, watch } from "vue";
import { useRegisterSW } from "virtual:pwa-register/vue";

/** The event Chrome fires when the app becomes installable. Not in lib.dom. */
interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const deferredPrompt = ref<InstallPromptEvent | null>(null);
const canInstall = ref(false);
const online = ref(navigator.onLine);
/** True from the moment the network drops until it comes back *and* is used. */
const wasOffline = ref(false);

let started = false;

/**
 * `useRegisterSW` must be called inside an effect scope on some Vue versions,
 * and exactly once regardless. Hoisting its refs out here keeps both true
 * while still letting any component read the result.
 */
const needsUpdate = ref(false);
const offlineReady = ref(false);
let doUpdate: (reload?: boolean) => Promise<void> = async () => {};
/** The installed-but-not-yet-active worker, when we found it ourselves. */
let waiting: ServiceWorker | null = null;
let registered: ServiceWorkerRegistration | null = null;

/**
 * Opened from the home screen / as a desktop app, rather than in a browser tab.
 *
 * Nobody is asked before an update any more — not even here. Releases come
 * several times a day and the full-screen «نسخه‌ی جدید» dialog that used to
 * announce each one had everyone pressing the same button all day. Both a
 * browser tab and the installed app now take a release quietly: the next page
 * change loads it (reloadIfStale), and so does coming back to the app after
 * a long while away (RESUME_RELOAD_MS) — the installed app is resumed for
 * days without ever loading a page, and that is the moment nothing typed can
 * be lost.
 */
const standalone =
  window.matchMedia("(display-mode: standalone)").matches ||
  // iOS Safari's own flag, which predates the standard and is still the only
  // way to tell there.
  (navigator as unknown as { standalone?: boolean }).standalone === true;

/** This tab has switched to a new release; its next page change must load it. */
let staleTab = false;
/** «به‌روزرسانی» was pressed: reload the moment the new worker takes over. */
let reloadWhenActive = false;
/** Away at least this long, then back on a stale release: reload on return. */
const RESUME_RELOAD_MS = 30 * 60 * 1000;
let hiddenAt = 0;

/**
 * A browser tab: let the new worker take over now, without a word and without
 * reloading — the page being worked on stays exactly as it is. The reload
 * happens on the next navigation instead, when nothing typed can be lost.
 */
function activateQuietly() {
  const fresh = waiting ?? registered?.waiting ?? null;
  needsUpdate.value = false;
  waiting = null;
  if (!fresh) return;
  staleTab = true;
  fresh.postMessage({ type: "SKIP_WAITING" });
}

/**
 * Called by the router before every page change. When this tab is running an
 * old release, the change becomes a full load of `href` — which fetches the
 * new release — instead of an in-app navigation. Returns true when it did so.
 */
export function reloadIfStale(href: string): boolean {
  if (!staleTab) return false;
  staleTab = false;
  window.location.assign(href);
  return true;
}

/** Ask the server whether a newer bundle exists. Never throws. */
function checkNow(): Promise<void> {
  return registered ? registered.update().then(() => {}, () => {}) : Promise.resolve();
}

function start() {
  if (started) return;
  started = true;

  const { needRefresh, offlineReady: ready, updateServiceWorker } = useRegisterSW({
    // The plugin reloads the page itself the moment a new worker takes over,
    // unless told otherwise. That reload is wanted only after «به‌روزرسانی»;
    // a browser tab updated quietly keeps its page until the next navigation.
    onNeedReload() {
      if (reloadWhenActive) window.location.reload();
      else staleTab = true;
    },
    onRegisteredSW(_url, registration) {
      if (!registration) return;
      registered = registration;

      // Chrome only checks for a new worker on navigation, and this app is a
      // SPA: an installed app on a phone is resumed from the background for
      // days without ever navigating, so it would never learn of a release.
      // Check every 15 minutes, and every time the app comes back on screen
      // — that is the moment someone opens it from the home screen.
      setInterval(checkNow, 15 * 60 * 1000);
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") {
          hiddenAt = Date.now();
          return;
        }
        // Back after a long while on an old release: nobody is half-way
        // through a form they left half an hour ago, so load the new one now.
        if (staleTab && hiddenAt && Date.now() - hiddenAt >= RESUME_RELOAD_MS) {
          staleTab = false;
          window.location.reload();
          return;
        }
        checkNow();
      });

      // A worker that was *already* waiting when this page loaded.
      //
      // The plugin's own flag is driven by workbox's `waiting` event, which
      // fires for the worker this page instance installed — so dismissing the
      // prompt and then refreshing (the most natural thing to do) left the
      // update sitting there, installed and waiting, with nothing ever
      // offering it again. Checked directly here instead.
      const promote = () => {
        if (registration.waiting && navigator.serviceWorker.controller) {
          waiting = registration.waiting;
          activateQuietly();
        }
      };
      promote();
      registration.addEventListener("updatefound", () => {
        const fresh = registration.installing;
        fresh?.addEventListener("statechange", () => {
          if (fresh.state === "installed") promote();
        });
      });
    },
  });

  // Mirrored rather than re-exported: callers get stable readonly refs whose
  // identity does not depend on when the worker happened to register.
  watch(
    needRefresh,
    (v) => {
      if (v) activateQuietly();
    },
    { immediate: true },
  );
  watch(ready, (v) => (offlineReady.value = v), { immediate: true });
  doUpdate = updateServiceWorker;

  window.addEventListener("beforeinstallprompt", (e) => {
    // Chrome shows its own mini-infobar unless this is prevented; we would
    // rather offer it from the menu, where it is not in the way of work.
    e.preventDefault();
    deferredPrompt.value = e as InstallPromptEvent;
    canInstall.value = true;
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt.value = null;
    canInstall.value = false;
  });

  window.addEventListener("online", () => (online.value = true));
  window.addEventListener("offline", () => {
    online.value = false;
    wasOffline.value = true;
  });
}

export function usePwa() {
  start();

  /** Fire the browser's own install dialog. One shot — the event is spent. */
  async function install(): Promise<boolean> {
    const evt = deferredPrompt.value;
    if (!evt) return false;
    await evt.prompt();
    const { outcome } = await evt.userChoice;
    deferredPrompt.value = null;
    canInstall.value = false;
    return outcome === "accepted";
  }

  /**
   * Activate the waiting worker and reload onto the new bundle.
   *
   * Told to the worker directly when we are the ones who found it, since the
   * plugin's helper only knows about workers it saw install. Either way the
   * reload waits for `controllerchange`: reloading first would just fetch the
   * old bundle from the old worker and change nothing, which reads as a
   * button that does not work.
   */
  async function update() {
    needsUpdate.value = false;
    // The plugin's path reloads through onNeedReload; the direct one below
    // through controllerchange.
    reloadWhenActive = !waiting;
    if (waiting) {
      navigator.serviceWorker.addEventListener(
        "controllerchange",
        () => window.location.reload(),
        { once: true },
      );
      waiting.postMessage({ type: "SKIP_WAITING" });
      waiting = null;
      return;
    }
    await doUpdate(true);
  }

  /**
   * «تازه‌سازی» — the reload an installed app has no browser button for.
   * Looks for a new release first: if one is waiting, installing it *is*
   * the refresh; otherwise the page is simply reloaded.
   */
  async function refresh() {
    await Promise.race([checkNow(), new Promise((r) => setTimeout(r, 3000))]);
    if (needsUpdate.value || registered?.waiting) {
      if (!waiting && registered?.waiting) waiting = registered.waiting;
      await update();
      return;
    }
    window.location.reload();
  }

  /** Already installed? Then «نصب برنامه» would be a button to nowhere. */
  const isInstalled = standalone;

  return {
    needsUpdate: readonly(needsUpdate),
    offlineReady: readonly(offlineReady),
    canInstall: readonly(canInstall),
    online: readonly(online),
    wasOffline: readonly(wasOffline),
    isInstalled,
    install,
    update,
    refresh,
  };
}
