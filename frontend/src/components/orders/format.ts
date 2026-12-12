/**
 * How an order row reads on screen.
 *
 * Mixed Persian text and Latin digits in one string («چاپی55 · 240×79»)
 * is what made the first version unreadable: the browser's bidi algorithm
 * reorders the runs. Everything here comes out in Persian digits and in
 * reading order, so it can sit in an RTL line as plain text.
 */
import type { Line, LineBrief } from "@/api/orders";
import { faDigits } from "@/utils/jalali";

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
export function sizeText(l: { width_mm: number | null; length_m: number | null }): string {
  return l.width_mm && l.length_m ? `${faDigits(l.width_mm)} × ${faDigits(l.length_m)}` : "";
}

/** «گرماژ ۵۵ · حرارتی · ساده · بانک رفاه» — the rest of the spec. */
export function specRest(l: Partial<Line>): string {
  return [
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
 * The road of one row, for the stepper: three signatures, then
 * production (only if some of it is made), dispatch and delivery.
 */
export function steps(l: Line): Step[] {
  const p = l.progress;
  const stopped = ["rejected", "cancelled"].includes(l.stage);
  const back = l.stage === "revision";
  const reviewAt = REVIEW.indexOf(l.stage);
  const signed = (i: number) =>
    l.stage === "execution" || l.stage === "done" || (reviewAt >= 0 && i < reviewAt);
  const sig = (key: string, label: string, i: number): Step => ({
    key, label,
    state: signed(i) ? "done" : reviewAt === i ? "current" : "todo",
  });
  const out: Step[] = [
    sig("sales", "مدیر فروش", 0),
    sig("support", "پشتیبانی", 1),
    sig("ceo", "مدیرعامل", 2),
  ];
  const running = l.stage === "execution" || l.stage === "done";
  const makes = p.to_produce > 0 || (!running && l.allocation.produce > 0);
  out.push({
    key: "make", label: "تولید",
    state: !makes && running ? "skip"
      : running && p.to_produce > 0 && p.produced >= p.to_produce ? "done"
      : running && p.to_produce > 0 ? "current" : "todo",
  });
  const total = l.rolls || 1;
  out.push({
    key: "ship", label: "ارسال",
    state: p.shipped >= total ? "done" : running && (p.shipped > 0 || !makes || p.produced >= p.to_produce) ? "current" : "todo",
  });
  out.push({
    key: "deliver", label: "تحویل",
    state: l.stage === "done" ? "done" : p.delivered > 0 ? "current" : "todo",
  });
  if (stopped || back) {
    const at = out.findIndex((s) => s.state === "current");
    const i = at >= 0 ? at : out.findIndex((s) => s.state === "todo");
    if (i >= 0) out[i] = { ...out[i], state: "stop" };
  }
  return out;
}

/** One short phrase: where the row is, in the words people use. */
export function statusText(l: Line): string {
  if (l.stage === "execution") return faDigits(l.track_label);
  return l.stage_label;
}

export function statusTone(l: { stage: string; my_role?: string | null }): string {
  if (l.my_role) return "text-amber-700";
  return ({
    done: "text-emerald-700", rejected: "text-red-600", cancelled: "text-slate-400",
    revision: "text-orange-600", execution: "text-sky-700", draft: "text-slate-500",
  } as Record<string, string>)[l.stage] ?? "text-slate-600";
}
