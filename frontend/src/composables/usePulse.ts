import { onBeforeUnmount, onMounted, ref } from "vue";
import api from "@/api/client";

/**
 * The app's one background request: presence, the bell, the chat badge and
 * the menu's counts together (POST /auth/pulse/). Every shell and the bell
 * call `usePulse()`; however many do, one timer runs.
 */
export const pulse = {
  notifications: ref(0),
  messages: ref(0),
  orders: ref(0),
  approvals: ref(0),
};

const TICK = 30_000;
let users = 0;
let badgeUsers = 0;
let timer = 0;
let first = 0;
let ticks = 0;

async function beat(badges: boolean) {
  try {
    const { data } = await api.post("/auth/pulse/", { badges });
    for (const k of Object.keys(pulse) as (keyof typeof pulse)[]) {
      if (k in data) pulse[k].value = data[k];
    }
  } catch { /* the next beat catches up */ }
}

/** Something just arrived: count it now. */
export function beatNow() {
  if (users > 0) beat(false);
}

function tick() {
  ticks += 1;
  // In the background only presence matters (online = seen within 2 minutes).
  if (document.hidden) {
    if (ticks % 3 === 0) beat(false);
    return;
  }
  beat(badgeUsers > 0 && ticks % 2 === 0);
}

function onVisible() {
  if (!document.hidden) beat(badgeUsers > 0);
}

export function usePulse(options: { badges?: boolean } = {}) {
  onMounted(() => {
    users += 1;
    if (options.badges) badgeUsers += 1;
    // The shell and its bell mount together: one first beat for both.
    window.clearTimeout(first);
    first = window.setTimeout(() => beat(badgeUsers > 0), 0);
    if (users === 1) {
      timer = window.setInterval(tick, TICK);
      document.addEventListener("visibilitychange", onVisible);
    }
  });
  onBeforeUnmount(() => {
    users -= 1;
    if (options.badges) badgeUsers -= 1;
    if (users === 0) {
      window.clearTimeout(first);
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      // Signed out: the next account must not see this one's counts.
      for (const r of Object.values(pulse)) r.value = 0;
    }
  });
}
