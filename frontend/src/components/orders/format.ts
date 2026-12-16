/**
 * How an order row reads on screen.
 *
 * Mixed Persian text and Latin digits in one string («چاپی55 · 240×79»)
 * is what made the first version unreadable: the browser's bidi algorithm
 * reorders the runs. Everything here comes out in Persian digits and in
 * reading order, so it can sit in an RTL line as plain text.
 */
import type { Line, LineBrief } from "@/api/orders";
import { faDigits, jalaliLabel, todayIso } from "@/utils/jalali";

export const fa = (v: number | string | null | undefined): string =>
  v === null || v === undefined || v === "" ? "" : faDigits(new Intl.NumberFormat("en-US").format(Number(v)).replace(/,/g, "٬"));

/**
 * «برگه ۱۲», or «برگه ۱ - دمو» for a demo sheet: demos count on their own
 * series, so the word has to be on the label, not only in a colour.
 */
export function sheetLabel(number: string, demo = false): string {
  if (!number) return demo ? "پیش‌نویس دمو" : "پیش‌نویس";
  const n = Number(number.split("-").pop());
  return `برگه ${fa(n)}${demo ? " - دمو" : ""}`;
}

/** «۷۹ × ۲۴۰» — width first, as the trade says it. */
export function sizeText(l: { width_mm: number | null; length_m: number | null; height_mm?: number | null }): string {
  const second = l.length_m || l.height_mm;
  return l.width_mm && second ? `${faDigits(l.width_mm)} × ${faDigits(second)}` : "";
}

const ITEM: Record<string, string> = { roll: "رول", label: "لیبل", ribbon: "ریبون" };

/** «رول ۷۹ × ۲۴۰», «رول ۷۹ × ۲۳۰ بنکیت», «لیبل ۵۷ × ۴۰», «ریبون ۱۱۰ × ۳۰۰» — the row's name. */
export function itemTitle(l: { item?: string; product_label?: string; label?: string; variant?: string; width_mm: number | null; length_m: number | null; height_mm?: number | null }): string {
  const size = sizeText(l);
  return size ? [`${ITEM[l.item ?? "roll"]} ${size}`, faDigits(l.variant ?? "")].filter(Boolean).join(" ") : l.product_label || l.label || "";
}

/** «تک ردیفه», «سه ردیفه». */
export const ROWS = ["", "تک", "دو", "سه", "چهار", "پنج", "شش"];
export const rowsText = (n: number | null | undefined) => (n ? `${ROWS[n] ?? faDigits(n)} ردیفه` : "");

/** «گرماژ ۵۵ · حرارتی · ساده · بانک رفاه» — the rest of the spec. */
export function specRest(l: Partial<Line>): string {
  return [
    rowsText(l.label_rows), l.labels_per_roll ? `${fa(l.labels_per_roll)} تایی` : "",
    l.grammage ? `گرماژ ${faDigits(l.grammage)}` : "",
    l.paper_type, l.print_type, l.print_text,
  ].filter(Boolean).join(" · ");
}

/** For a brief row (no width/length fields): turn the server's spec into Persian digits. */
export function briefSpec(l: LineBrief): string {
  return faDigits(l.spec.replace(/(\d+)×(\d+)/, "$1 × $2").replace(/(\d+)گ/, "گرماژ $1"));
}

export type StepState = "done" | "current" | "todo" | "skip" | "stop";
export interface Step { key: string; label: string; state: StepState }

const REVIEW = ["sales", "support", "ceo"];

/**
 * The road of one row, for the stepper: three signatures, the factory (only
 * if some of it is theirs), مدیر فروش's «ارسال شود», dispatch and delivery.
 */
export function steps(l: Line): Step[] {
  const stopped = ["rejected", "cancelled"].includes(l.stage);
  const back = l.stage === "revision";
  const reviewAt = REVIEW.indexOf(l.stage);
  const running = l.stage === "execution";
  const done = l.stage === "done";
  const sig = (key: string, label: string, i: number): Step => ({
    key, label,
    state: running || done || (reviewAt >= 0 && i < reviewAt) ? "done" : reviewAt === i ? "current" : "todo",
  });
  const openJob = (l.jobs ?? []).some((j) => !["done", "cancelled"].includes(j.status));
  const loads = (l.dispatches ?? []).filter((d) => d.status !== "cancelled");
  const asked = loads.some((d) => d.status === "ready" && d.release !== "ok");
  const cleared = loads.some((d) => d.status === "ready" && d.release === "ok");
  const onRoad = loads.some((d) => d.status === "shipped");
  const factory = l.allocation.factory + l.allocation.produce > 0;
  const after = (current: boolean, finished: boolean): StepState =>
    done ? "done" : !running ? "todo" : current ? "current" : finished ? "done" : "todo";
  const settled = running && !openJob && loads.length > 0;
  const out: Step[] = [
    sig("sales", "مدیر فروش", 0),
    sig("support", "پشتیبانی", 1),
    sig("ceo", "مدیرعامل", 2),
    { key: "make", label: "کارخانه", state: (running || done) && !factory ? "skip" : after(openJob, true) },
    { key: "release", label: "تأیید ارسال", state: after(asked, settled) },
    { key: "ship", label: "ارسال", state: after(cleared, settled && !asked) },
    { key: "deliver", label: "تحویل", state: after(onRoad, false) },
  ];
  if (stopped || back) {
    const at = out.findIndex((s) => s.state === "current");
    const i = at >= 0 ? at : out.findIndex((s) => s.state === "todo");
    if (i >= 0) out[i] = { ...out[i], state: "stop" };
  }
  return out;
}

/** What a row asks of the reader, in their own terms. */
const TODO: Record<string, string> = {
  sign: "منتظر تأیید شما", revise: "برگشته برای اصلاح شما", supply: "منتظر پاسخ شما",
  release: "ارسال شود؟ منتظر شما", ship: "ارسالش با شماست", make: "در دست تولید",
};

/** One short phrase: where the row is, in the words people use. */
export function statusText(l: Line): string {
  const mine = l.todo.find((t) => t !== "make");
  if (mine) return TODO[mine];
  if (l.stage === "execution") return faDigits(l.track_label);
  return l.waiting_for.length ? `${l.stage_label}: ${l.waiting_for.join("، ")}` : l.stage_label;
}

/** «۱٬۰۰۰ انبار تهران، ۲٬۰۰۰ کارخانه» — once پشتیبانی has answered. */
export function supplyText(l: Line): string {
  const a = l.allocation;
  // Until the factory answers, its share may come from stock or the line.
  const open = !["execution", "done"].includes(l.stage) || (l.jobs ?? []).some((j) => j.status === "queued");
  return [
    a.tehran ? `${fa(a.tehran)} انبار تهران` : "",
    a.factory ? `${fa(a.factory)} انبار کارخانه` : "",
    a.produce ? `${fa(a.produce)} ${open ? "کارخانه" : "تولید"}` : "",
  ].filter(Boolean).join("، ");
}

/** The rest of the paper form's columns, for reading on the row itself. */
export function facts(l: Line): { k: string; v: string; hot?: boolean }[] {
  const pack = [l.carton_type, l.cartons ? `${fa(l.cartons)} کارتن${l.per_carton ? ` ${fa(l.per_carton)}تایی` : ""}` : ""].filter(Boolean).join("، ");
  return [
    { k: "بسته‌بندی", v: pack },
    { k: "تسویه", v: faDigits(l.settlement || "") },
    { k: "تأمین", v: supplyText(l) },
    { k: "تحویل تا", v: l.due_date ? jalaliLabel(l.due_date) : "", hot: !!l.due_date && l.stage !== "done" && l.due_date < todayIso() },
    { k: "توضیح", v: l.note },
  ].filter((x) => x.v);
}

export function statusTone(l: { stage: string; todo: string[] }): string {
  if (l.todo.some((t) => t !== "make")) return "text-amber-700";
  return ({
    done: "text-emerald-700", rejected: "text-red-600", cancelled: "text-slate-400",
    revision: "text-orange-600", execution: "text-sky-700", draft: "text-slate-500",
  } as Record<string, string>)[l.stage] ?? "text-slate-600";
}
