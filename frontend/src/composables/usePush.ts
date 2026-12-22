/**
 * Notifications on the device itself — the phone's shade, the desktop's
 * corner — with the app closed. The sending half is backend/apps/core/push.py,
 * the showing half public/push-sw.js; this is the part a person switches on.
 *
 * One state for the whole app:
 *   unsupported — this browser has no Web Push (or the page is not on HTTPS)
 *   install     — iPhone / iPad: only an app on the home screen may notify
 *   denied      — refused in the browser; only its own settings can undo that
 *   off / on    — ours to switch
 */
import { readonly, ref } from "vue";
import api from "@/api/client";
import { store } from "@/lib/storage";

export type PushState = "checking" | "unsupported" | "install" | "denied" | "off" | "on";

const state = ref<PushState>("checking");
const busy = ref(false);
/** Switched off by hand on this device: not switched back on at the next visit. */
const OFF_KEY = "push:off";

const ios =
  /iP(hone|ad|od)/.test(navigator.userAgent) ||
  (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
const installed =
  window.matchMedia("(display-mode: standalone)").matches ||
  (navigator as unknown as { standalone?: boolean }).standalone === true;

/** The app's worker, once it is running; null when there is none (`npm run dev`). */
async function worker(): Promise<ServiceWorkerRegistration | null> {
  return Promise.race([
    navigator.serviceWorker.ready,
    new Promise<null>((r) => setTimeout(() => r(null), 15_000)),
  ]);
}

function keyBytes(key: string): Uint8Array<ArrayBuffer> {
  const raw = atob(key.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** Subscribe this browser (or keep its subscription) and tell the server whose it is. */
async function register(): Promise<void> {
  const reg = await worker();
  if (!reg) throw new Error("برنامه هنوز کامل بارگذاری نشده؛ صفحه را تازه کنید و دوباره بزنید.");
  const key = keyBytes((await api.get<{ key: string }>("/executive/push/")).data.key);
  let sub = await reg.pushManager.getSubscription();
  const had = sub?.options.applicationServerKey;
  if (sub && had && String(new Uint8Array(had)) !== String(key)) {
    // The server's key changed: what this browser holds can no longer be sent to.
    await sub.unsubscribe();
    sub = null;
  }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await api.post("/executive/push/", sub.toJSON());
}

/** Once per visit, signed in: what this device can do, and its subscription kept fresh. */
async function check(): Promise<void> {
  if (!supported) {
    state.value = ios && !installed ? "install" : "unsupported";
    return;
  }
  if (Notification.permission === "denied") state.value = "denied";
  else if (Notification.permission === "default" || store.get(OFF_KEY)) state.value = "off";
  else {
    try {
      await register();
      state.value = "on";
    } catch {
      state.value = "off";
    }
  }
}

/** From a click only — browsers ignore a permission request that is not. */
async function enable(): Promise<void> {
  busy.value = true;
  try {
    const permission = await Notification.requestPermission();
    if (permission !== "granted") {
      state.value = permission === "denied" ? "denied" : "off";
      return;
    }
    await register();
    store.remove(OFF_KEY);
    state.value = "on";
  } finally {
    busy.value = false;
  }
}

async function subscription(): Promise<PushSubscription | null> {
  if (!supported) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return (await reg?.pushManager.getSubscription()) ?? null;
}

async function disable(): Promise<void> {
  busy.value = true;
  try {
    store.set(OFF_KEY, "1");
    const sub = await subscription();
    if (sub) {
      await sub.unsubscribe();
      await api.delete("/executive/push/", { data: { endpoint: sub.endpoint } });
    }
    state.value = "off";
  } finally {
    busy.value = false;
  }
}

async function test(): Promise<{ ok: boolean; detail: string }> {
  busy.value = true;
  try {
    const sub = await subscription();
    return (await api.post("/executive/push/test/", { endpoint: sub?.endpoint ?? "" })).data;
  } finally {
    busy.value = false;
  }
}

/**
 * Signing out: this browser stops showing the account's notifications. The
 * token is passed in because the store has already dropped it; and if the
 * server cannot be told, unsubscribing alone is enough to silence the device.
 */
export async function releaseDevice(access: string): Promise<void> {
  state.value = "checking";
  try {
    const sub = await subscription();
    if (!sub) return;
    const { endpoint } = sub;
    await sub.unsubscribe();
    await fetch(`${api.defaults.baseURL}/executive/push/`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${access}` },
      body: JSON.stringify({ endpoint }),
    });
  } catch {
    /* offline: the push service answers «gone» and the server forgets it then */
  }
}

export function usePush() {
  return { state: readonly(state), busy: readonly(busy), check, enable, disable, test };
}
