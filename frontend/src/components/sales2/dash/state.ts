/**
 * Where the dashboard is, kept in the URL.
 *
 * Every drill-down — a channel, a month, a province, a کارشناس, the invoices
 * behind a figure — is a `router.push`, so the browser's Back button (and
 * the «بازگشت» button) steps out of it again, and a link opens the same view.
 *
 * Answers are cached for two minutes, so switching between channels and
 * stepping back is instant instead of a skeleton and a jump to the top.
 */
import { computed, onBeforeUnmount, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { sales2Api, type DashChannel, type DashData, type DashParams } from "@/api/sales2";

export type Tab = DashChannel | "today" | "old";
export const CHANNEL_TABS: DashChannel[] = ["all", "team", "b2b", "organizational"];

/** What the invoices drawer shows: `all`, `day:2026-12-03`, `wd:3`, `prod:…`, `cat:…`. */
export type InvFilter = string;

export interface DashQuery {
  tab: Tab;
  from: string;
  to: string;
  province: number | null;
  /** The province the map is zoomed into — the geography section only. */
  geo: number | null;
  rep: number | null;
  /** The month whose کارنامه is open, `1405-09`. */
  month: string | null;
  inv: InvFilter | null;
  /** A section's detail: `metric` or `metric:repId`. */
  det: string | null;
}

const KEYS = ["tab", "from", "to", "province", "geo", "rep", "month", "inv", "det"] as const;

export function useDashState() {
  const route = useRoute();
  const router = useRouter();

  const q = computed<DashQuery>(() => {
    const s = (k: string) => (typeof route.query[k] === "string" ? (route.query[k] as string) : "");
    const n = (k: string) => (/^\d+$/.test(s(k)) ? Number(s(k)) : null);
    const tab = s("tab") as Tab;
    return {
      tab: (["all", "team", "b2b", "organizational", "today", "old"] as Tab[]).includes(tab) ? tab : "all",
      from: /^\d{4}-\d{2}$/.test(s("from")) ? s("from") : "",
      to: /^\d{4}-\d{2}$/.test(s("to")) ? s("to") : "",
      province: n("province"),
      geo: n("geo"),
      rep: n("rep"),
      month: /^\d{4}-\d{2}$/.test(s("month")) ? s("month") : null,
      inv: s("inv") || null,
      det: s("det") || null,
    };
  });

  function build(patch: Partial<DashQuery>) {
    const next: Record<string, string> = {};
    for (const [k, v] of Object.entries(route.query)) {
      if (!(KEYS as readonly string[]).includes(k) && typeof v === "string") next[k] = v;
    }
    const merged = { ...q.value, ...patch };
    for (const k of KEYS) {
      const v = merged[k];
      if (v != null && v !== "" && !(k === "tab" && v === "all")) next[k] = String(v);
    }
    return { query: next };
  }

  /** A step in: Back undoes it. */
  const push = (patch: Partial<DashQuery>) => router.push(build(patch));
  /** A setting, not a step (sorting, the first range the server chose). */
  const replace = (patch: Partial<DashQuery>) => router.replace(build(patch));

  /** Back within the dashboard, or — on a fresh link — drop the last filter. */
  function back() {
    const st = window.history.state as { back?: string | null } | null;
    if (st?.back && st.back.startsWith("/sales2")) return router.back();
    const v = q.value;
    if (v.det) return push({ det: null });
    if (v.inv) return push({ inv: null });
    if (v.rep) return push({ rep: null });
    if (v.month) return push({ month: null });
    if (v.geo) return push({ geo: null });
    if (v.province) return push({ province: null });
    if (v.tab !== "all") return push({ tab: "all" });
  }

  return { q, push, replace, back };
}

// ---- cache ------------------------------------------------------------------
const cache = new Map<string, { at: number; p: Promise<DashData> }>();
const TTL = 120_000;

export function fetchDash(p: DashParams): Promise<DashData> {
  const key = JSON.stringify(p);
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < TTL) return hit.p;
  const pr = sales2Api.analytics(p);
  cache.set(key, { at: Date.now(), p: pr });
  pr.catch(() => cache.delete(key));
  return pr;
}

/**
 * Hold the page still behind a card or drawer. Counted, because they stack: a
 * drawer closing over the month's card must not set the page scrolling again.
 */
let locks = 0;
export function useScrollLock() {
  onMounted(() => { if (locks++ === 0) document.body.style.overflow = "hidden"; });
  onBeforeUnmount(() => { if (--locks === 0) document.body.style.overflow = ""; });
}

export function invLabel(inv: InvFilter, weekdays: string[]): string {
  const [kind, ...rest] = inv.split(":");
  const v = rest.join(":");
  if (kind === "day") return `فاکتورهای ${new Date(v).toLocaleDateString("fa-IR", { day: "numeric", month: "long" })}`;
  if (kind === "wd") return `فاکتورهای روزهای ${weekdays[Number(v)] ?? ""}`;
  if (kind === "prod") return `فاکتورهای ${v}`;
  if (kind === "cat") return `فاکتورهای گروه ${v}`;
  if (kind === "prov") return "فاکتورهای این استان";
  return "همه‌ی فاکتورهای این بازه";
}
