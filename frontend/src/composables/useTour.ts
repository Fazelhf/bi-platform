import { computed, reactive } from "vue";
import { store } from "@/lib/storage";
import type { Placement, ResolvedStep, Tour, TourStep } from "@/lib/tour/types";

/**
 * One tour at a time, app-wide: TourHost (mounted once in App.vue) draws
 * whatever this holds, and the «راهنما» button in each shell starts it.
 */
const state = reactive({
  open: false,
  tour: null as Tour | null,
  steps: [] as ResolvedStep[],
  index: 0,
  /** Something else is talking (the «چی تازه است؟» announcement): no auto-start. */
  held: false,
});

const SEEN_KEY = "tour.seen";

function seenIds(): string[] {
  return store.getJSON<string[]>(SEEN_KEY, []);
}

export function tourSeen(id: string): boolean {
  return seenIds().includes(id);
}

/** Any tour at all has been shown here — after the first, none starts by itself. */
export function anyTourSeen(): boolean {
  return seenIds().length > 0;
}

export function markSeen(id: string) {
  const ids = seenIds();
  if (!ids.includes(id)) store.setJSON(SEEN_KEY, [...ids, id]);
}

/** Forget every «seen» — the profile page's «نمایش دوباره‌ی راهنماها». */
export function resetTours() {
  store.remove(SEEN_KEY);
}

/** On screen and not hidden by `display:none` or a collapsed parent. */
function visible(el: Element): el is HTMLElement {
  if (!(el instanceof HTMLElement)) return false;
  const r = el.getBoundingClientRect();
  if (r.width < 4 || r.height < 4) return false;
  // Off-canvas (the phone's closed menu drawer) counts as hidden.
  if (r.right <= 0 || r.left >= window.innerWidth) return false;
  const cs = getComputedStyle(el);
  return cs.visibility !== "hidden" && cs.display !== "none" && Number(cs.opacity) > 0.05;
}

function text(v: TourStep["title"], el: HTMLElement | null): string {
  return typeof v === "function" ? (el ? v(el) : "") : v;
}

/** Turn the tour's declared steps into the ones this page can show now. */
export function resolveSteps(steps: TourStep[]): ResolvedStep[] {
  const out: ResolvedStep[] = [];
  const used = new Set<HTMLElement>();
  for (const s of steps) {
    let reqEl: HTMLElement | null = null;
    if (s.requires) {
      reqEl = (Array.from(document.querySelectorAll(s.requires)).find(visible) as HTMLElement | undefined) ?? null;
      if (!reqEl) continue;
    }
    const placement: Placement = s.placement ?? "auto";
    const mood = s.mood ?? (s.target || s.each ? "point" : "talk");
    if (s.each) {
      for (const el of Array.from(document.querySelectorAll(s.each))) {
        if (!visible(el) || used.has(el)) continue;
        used.add(el);
        const title = text(s.title, el);
        if (!title) continue;
        out.push({ el, title, body: text(s.body, el), placement, mood });
      }
      continue;
    }
    if (s.target) {
      const el = Array.from(document.querySelectorAll(s.target)).find(visible);
      if (!el || used.has(el)) continue;
      used.add(el);
      out.push({ el, title: text(s.title, el), body: text(s.body, el), placement, mood, choice: s.choice });
      continue;
    }
    out.push({
      el: null,
      title: text(s.title, reqEl),
      body: text(s.body, reqEl),
      placement,
      mood,
      choice: s.choice,
    });
  }
  return out;
}

export function useTour() {
  function start(tour: Tour) {
    const steps = resolveSteps(tour.steps);
    if (!steps.length) return;
    state.tour = tour;
    state.steps = steps;
    state.index = 0;
    state.open = true;
  }

  function close() {
    if (state.tour) markSeen(state.tour.id);
    state.open = false;
  }

  function next() {
    if (state.index < state.steps.length - 1) state.index++;
    else close();
  }

  /** Answer a step's question: «yes» splices its follow-up steps in after it. */
  async function choose(yes: boolean) {
    const step = state.steps[state.index];
    const c = step?.choice;
    if (!c) return next();
    if (yes) {
      c.onYes?.();
      // Let the page render what onYes switched to (and fetch its data).
      let extra: ResolvedStep[] = [];
      for (let i = 0; i < 12; i++) {
        await new Promise((r) => setTimeout(r, i ? 350 : 150));
        extra = resolveSteps(c.then);
        if (extra.length && !c.onYes) break;
        if (extra.length && i >= 2) break;
      }
      // Asked once: going back to it shows a plain step.
      state.steps.splice(state.index, 1, { ...step, choice: undefined }, ...extra);
    } else {
      state.steps.splice(state.index, 1, { ...step, choice: undefined });
    }
    next();
  }

  function prev() {
    if (state.index > 0) state.index--;
  }

  function go(i: number) {
    if (i >= 0 && i < state.steps.length) state.index = i;
  }

  const current = computed(() => (state.open ? state.steps[state.index] ?? null : null));

  return { state, current, start, close, next, prev, go, choose };
}
