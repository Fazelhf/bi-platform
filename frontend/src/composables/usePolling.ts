import { onBeforeUnmount, onMounted } from "vue";

/**
 * Run `fn` now and every `ms`, but only while the tab is on screen. People
 * leave the app open in several tabs all day; each of them polling in the
 * background is load the server spends on numbers nobody is looking at.
 * Coming back to a tab that missed a tick refreshes it at once.
 */
export function usePolling(fn: () => unknown, ms: number) {
  let timer = 0;
  let missed = false;
  function tick() {
    if (document.hidden) missed = true;
    else fn();
  }
  function onVisible() {
    if (document.hidden || !missed) return;
    missed = false;
    fn();
  }
  onMounted(() => {
    fn();
    timer = window.setInterval(tick, ms);
    document.addEventListener("visibilitychange", onVisible);
  });
  onBeforeUnmount(() => {
    window.clearInterval(timer);
    document.removeEventListener("visibilitychange", onVisible);
  });
}
