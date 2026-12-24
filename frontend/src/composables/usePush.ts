/**
 * Notifications on the device itself — the phone's shade, the desktop's
 * corner — with the app closed. The sending half is backend/apps/core/push.py,
 * the showing half public/push-sw.js; this is the browser's permission.
 *
 * Notifications are not a preference: there is no switch, only the permission
 * every browser insists on asking the person for. Once it is given, the device
 * is registered by itself at every visit.
 *
 * One state for the whole app:
 *   unsupported — this browser has no Web Push (or the page is not on HTTPS)
 *   install     — iPhone / iPad: only an app on the home screen may notify
 *   ask         — the browser has not been asked yet; needs one click
 *   denied      — refused in the browser; only its own settings can undo that
 *   connecting  — allowed; registering in the background, nobody waits for it
 *   failed      — allowed, but registering did not go through; tried again
 *   on          — registered
 */
import { readonly, ref } from "vue";
import api from "@/api/client";
import { store } from "@/lib/storage";

export type PushState = "checking" | "unsupported" | "install" | "ask" | "denied" | "connecting" | "failed" | "on";

const state = ref<PushState>("checking");
const busy = ref(false);
/** The browser's own Allow / Block box is open right now. */
const asking = ref(false);
// The old «off» switch's mark on this device; it no longer means anything.
store.remove("push:off");

export const ios =
  /iP(hone|ad|od)/.test(navigator.userAgent) ||
  (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
export const installed =
  window.matchMedia("(display-mode: standalone)").matches ||
  (navigator as unknown as { standalone?: boolean }).standalone === true;

export const mobile = ios || /Android/.test(navigator.userAgent);
export const windows = /Windows/.test(navigator.userAgent);

/**
 * The app's worker, once it is running; null when there is none (`npm run dev`).
 * On a first visit it runs only after the whole app is downloaded, which on a
 * slow line takes minutes — hence the long limit, and hence never in the way.
 */
async function worker(): Promise<ServiceWorkerRegistration | null> {
  if (import.meta.env.DEV) return (await navigator.serviceWorker.getRegistration()) ?? null;
  return Promise.race([
    navigator.serviceWorker.ready,
    new Promise<null>((r) => setTimeout(() => r(null), 180_000)),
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

let connecting: Promise<void> | null = null;
/** Raised on sign-out: a registration still under way no longer counts. */
let session = 0;

/** Register in the background; one attempt at a time. */
function connect(): Promise<void> {
  if (connecting) return connecting;
  const mine = session;
  state.value = "connecting";
  const attempt = register()
    .then(() => "on" as const, () => "failed" as const)
    .then((result) => {
      if (mine !== session) return;
      state.value = result;
      connecting = null;
    });
  connecting = attempt;
  return attempt;
}

/** What this device can do; where it is allowed, registered without asking. */
function check(): void {
  if (!supported) state.value = ios && !installed ? "install" : "unsupported";
  else if (Notification.permission === "denied") state.value = "denied";
  else if (Notification.permission === "default") state.value = "ask";
  else void connect();
}

/**
 * From a click only — browsers ignore a permission request that is not. Done
 * the moment the person has answered: the rest needs nothing from them.
 */
async function enable(): Promise<void> {
  asking.value = Notification.permission === "default";
  try {
    await Notification.requestPermission();
  } finally {
    asking.value = false;
  }
  check();
}

/** Allowed or blocked from the browser's own settings: followed without a reload. */
export async function watchPermission(changed: () => void): Promise<() => void> {
  try {
    const status = await navigator.permissions.query({ name: "notifications" });
    status.addEventListener("change", changed);
    return () => status.removeEventListener("change", changed);
  } catch {
    return () => {}; // An older browser: seen at the next visit.
  }
}

async function subscription(): Promise<PushSubscription | null> {
  if (!supported) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return (await reg?.pushManager.getSubscription()) ?? null;
}

/** Resolves true once this device's worker has shown the test, false if it never came. */
function arrival(ms: number): { seen: Promise<boolean>; stop: () => void } {
  let stop = () => {};
  const seen = new Promise<boolean>((resolve) => {
    const onMessage = (e: MessageEvent) => {
      if (e.data?.type === "notification" && !e.data.id) done(true);
    };
    const timer = window.setTimeout(() => done(false), ms);
    const done = (ok: boolean) => {
      window.clearTimeout(timer);
      navigator.serviceWorker.removeEventListener("message", onMessage);
      resolve(ok);
    };
    navigator.serviceWorker.addEventListener("message", onMessage);
    stop = () => done(false);
  });
  return { seen, stop };
}

type TestResult = { ok: boolean; detail: string; expired?: boolean };

/**
 * One notification, there and back. `ok` means this device's own browser
 * handed it to the system, not merely that the server sent it — after that
 * only the system's own settings can hide it.
 */
async function test(): Promise<TestResult> {
  busy.value = true;
  const { seen, stop } = arrival(20_000);
  try {
    const send = async () => {
      await register();
      const endpoint = (await subscription())?.endpoint ?? "";
      return (await api.post<TestResult>("/executive/push/test/", { endpoint })).data;
    };
    let result = await send();
    if (result.expired) {
      // The push service has dropped this subscription: a new one, once.
      await (await subscription())?.unsubscribe();
      result = await send();
    }
    if (!result.ok) return result;
    if (await seen) return { ok: true, detail: "اعلان به این دستگاه رسید و نمایش داده شد." };
    return { ok: false, detail: "سرور اعلان را فرستاد ولی هنوز به این دستگاه نرسیده؛ اینترنت یا فیلترشکن را بررسی کنید و دوباره بزنید." };
  } finally {
    stop();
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
  session += 1;
  connecting = null;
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
  return { state: readonly(state), busy: readonly(busy), asking: readonly(asking), check, enable, test };
}
