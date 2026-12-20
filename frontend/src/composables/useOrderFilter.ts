import { computed, reactive, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { Line } from "@/api/orders";

/**
 * کارشناس، وضعیت، کانال and dates — shared by the list and the report, and
 * kept in the address, so a number on the report opens exactly its rows.
 */
const KEYS = ["rep", "stage", "channel", "from", "to"] as const;
export type OrderFilter = Record<(typeof KEYS)[number], string>;

export const STATUS = [
  { value: "sales", label: "منتظر مدیر فروش" },
  { value: "support", label: "منتظر مدیر پشتیبانی" },
  { value: "ceo", label: "منتظر مدیرعامل" },
  { value: "execution", label: "در حال اجرا" },
  { value: "done", label: "تحویل شد" },
  { value: "revision", label: "برگشت برای اصلاح" },
  { value: "rejected", label: "رد شد" },
  { value: "cancelled", label: "لغو شد" },
  // Not where the row is now but what it has been through.
  { value: "back", label: "سابقه‌ی برگشت یا رد" },
];
/** «فروش نمابر مهر»: only مدیر پشتیبانی and مدیرعامل have it; no مدیر فروش on its road. */
export const PRIVATE_CHANNEL = "mehr";
export const CHANNELS = [
  { value: "team", label: "فروش همکار" }, { value: "b2b", label: "فروش B2B" },
  { value: "organizational", label: "فروش بانکی" }, { value: "psp", label: "فروش PSP" },
];

/** `sync`: write the filters to the address here; the list does it itself, with its tab and order. */
export function useOrderFilter(sync = false) {
  const route = useRoute();
  const router = useRouter();
  const f = reactive(Object.fromEntries(KEYS.map((k) => [k, String(route.query[k] ?? "")])) as OrderFilter);
  const params = computed(() => Object.fromEntries(KEYS.filter((k) => f[k]).map((k) => [k, f[k]])) as Record<string, string>);
  const active = computed(() => Object.keys(params.value).length);
  if (sync) watch(params, (p) => router.replace({ query: p }));
  const clear = () => KEYS.forEach((k) => { f[k] = ""; });

  function test(l: Line): boolean {
    const day = (l.submitted_at ?? "").slice(0, 10);
    return (!f.rep || l.rep === f.rep)
      && (!f.channel || l.channel === f.channel)
      && (!f.stage || (f.stage === "back" ? l.was_back : l.stage === f.stage))
      && (!f.from || (!!day && day >= f.from)) && (!f.to || (!!day && day <= f.to));
  }
  return { f, params, active, clear, test };
}

const ROAD = ["revision", "sales", "support", "ceo", "execution", "done", "rejected", "cancelled"];
const CLOSED = ["done", "rejected", "cancelled"];
const text = (a: string, b: string) => a.localeCompare(b, "fa");
/** Since when it stands where it is; finished rows wait for nobody. */
const since = (l: Line) => (CLOSED.includes(l.stage) ? "9" : l.stage_since ?? "9");
const due = (l: Line) => (CLOSED.includes(l.stage) ? "9999" : l.due_date ?? "9998");

/** How the list can be ordered. `flat`: by the row, so sheets come apart. */
export const SORTS: { key: string; label: string; flat: boolean; by: (a: Line, b: Line) => number }[] = [
  { key: "new", label: "تازه‌ترین", flat: false, by: (a, b) => b.sheet - a.sheet },
  { key: "old", label: "قدیمی‌ترین", flat: false, by: (a, b) => a.sheet - b.sheet },
  { key: "rep", label: "کارشناس", flat: true, by: (a, b) => text(a.rep, b.rep) },
  { key: "stage", label: "وضعیت", flat: true, by: (a, b) => ROAD.indexOf(a.stage) - ROAD.indexOf(b.stage) },
  { key: "wait", label: "بیشترین انتظار", flat: true, by: (a, b) => (since(a) < since(b) ? -1 : since(a) > since(b) ? 1 : 0) },
  { key: "due", label: "نزدیک‌ترین موعد تحویل", flat: true, by: (a, b) => (due(a) < due(b) ? -1 : due(a) > due(b) ? 1 : 0) },
  { key: "returns", label: "بیشترین برگشت", flat: true, by: (a, b) => b.returns - a.returns },
  { key: "customer", label: "خریدار", flat: true, by: (a, b) => text(a.customer_name, b.customer_name) },
  { key: "rolls", label: "بیشترین رول", flat: true, by: (a, b) => b.rolls - a.rolls },
];
