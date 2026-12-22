/**
 * How an order row reads on screen.
 *
 * Mixed Persian text and Latin digits in one string («چاپی55 · 240×79»)
 * is what made the first version unreadable: the browser's bidi algorithm
 * reorders the runs. Everything here comes out in Persian digits and in
 * reading order, so it can sit in an RTL line as plain text.
 */
import type { Line, LineBrief, Me } from "@/api/orders";
import { PRIVATE_CHANNEL } from "@/composables/useOrderFilter";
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
  // «فروش نمابر مهر» counts on a series of its own too.
  return `${number.includes("NM-") ? "نمابر مهر" : "برگه"} ${fa(n)}${demo ? " - دمو" : ""}`;
}

/** The product's whole name, exactly as it was entered, in Persian digits. */
export const itemTitle = (l: { title?: string; label?: string }): string => faDigits(l.title ?? l.label ?? "");

/** Already said in the name? (آرپا writes ي and ك.) */
const plain = (s: string) => s.replace(/ي/g, "ی").replace(/ك/g, "ک");

/** «تک ردیفه», «سه ردیفه». */
export const ROWS = ["", "تک", "دو", "سه", "چهار", "پنج", "شش"];
export const rowsText = (n: number | null | undefined) => (n ? `${ROWS[n] ?? faDigits(n)} ردیفه` : "");

/** «گرماژ ۵۵ · حرارتی · ساده · بانک رفاه» — the rest of the spec. */
export function specRest(l: Partial<Line> & { label?: string }): string {
  const name = plain(l.title ?? l.label ?? "");
  return [
    l.other_size ? `سایز ${faDigits(l.other_size)}` : "",
    rowsText(l.label_rows), l.labels_per_roll ? `${fa(l.labels_per_roll)} تایی` : "",
    l.grammage ? `گرماژ ${faDigits(l.grammage)}` : "",
    ...[l.paper_type, l.print_type, l.print_text].filter((v) => v && !name.includes(plain(v))),
  ].filter(Boolean).join(" · ");
}

/** For a brief row (no width/length fields): turn the server's spec into Persian digits. */
export const briefSpec = (l: LineBrief): string => specFa(l.spec);
export function specFa(spec: string): string {
  return faDigits(spec.replace(/(\d+)×(\d+)/, "$1 × $2").replace(/(\d+)گ/, "گرماژ $1"));
}

export type StepState = "done" | "current" | "todo" | "skip" | "stop";
export interface Step { key: string; label: string; state: StepState }

const REVIEW = ["sales", "support", "ceo"];

/**
 * The road of one row, for the stepper: three signatures, the factory (only
 * if some of it is theirs; «تأمین» for labels and ribbons), مدیر فروش's «ارسال شود», dispatch and delivery.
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
  const inWork = !!openJob(l);
  const loads = (l.dispatches ?? []).filter((d) => d.status !== "cancelled");
  const asked = loads.some((d) => d.status === "ready" && d.release !== "ok");
  const cleared = loads.some((d) => d.status === "ready" && d.release === "ok");
  const onRoad = loads.some((d) => d.status === "shipped");
  const factory = l.allocation.factory + l.allocation.produce > 0;
  const after = (current: boolean, finished: boolean): StepState =>
    done ? "done" : !running ? "todo" : current ? "current" : finished ? "done" : "todo";
  const settled = running && !inWork && loads.length > 0;
  const all: Step[] = [
    sig("sales", "مدیر فروش", 0),
    sig("support", "پشتیبانی", 1),
    sig("ceo", "مدیرعامل", 2),
    { key: "make", label: l.bought ? "تأمین" : "کارخانه", state: (running || done) && !factory ? "skip" : after(inWork, true) },
    { key: "release", label: "تأیید ارسال", state: after(asked, settled) },
    { key: "ship", label: "ارسال", state: after(cleared, settled && !asked) },
    { key: "deliver", label: "تحویل", state: after(onRoad, false) },
  ];
  const out = l.channel === PRIVATE_CHANNEL ? all.filter((s) => s.key !== "sales" && s.key !== "release") : all;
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
  release: "ارسال شود؟ منتظر شما", ship: "ارسالش با شماست", shortage: "کسری؛ منتظر تصمیم شما",
};

/** One short phrase: where the row is, in the words people use. */
export function statusText(l: Line): string {
  const mine = l.todo.find((t) => t !== "make");
  if (mine) return mine === "supply" && (l.bought || l.on_plan) ? (l.bought ? "سفارش گذاشتن با شما" : "منتظر برنامه‌ریزی شما") : TODO[mine];
  if (l.stage === "execution") return faDigits(l.track_label);
  return l.waiting_for.length ? `${l.stage_label}: ${l.waiting_for.join("، ")}` : l.stage_label;
}

/** «۱٬۰۰۰ انبار تهران، ۲٬۰۰۰ کارخانه» — once پشتیبانی has answered. */
export function supplyText(l: Line): string {
  const a = l.allocation;
  // Until the factory answers, its share may come from stock or the line.
  const open = !["execution", "done"].includes(l.stage) || (l.jobs ?? []).some((j) => j.process === "slitting" && j.status === "queued");
  return [
    a.tehran ? `${fa(a.tehran)} انبار تهران` : "",
    a.factory ? `${fa(a.factory)} انبار کارخانه` : "",
    a.produce ? `${fa(a.produce)} ${l.bought ? (open ? "تأمین با پشتیبانی" : "تأمین") : open ? "کارخانه" : "تولید"}` : "",
  ].filter(Boolean).join("، ");
}

const openJob = (l: Line) => (l.jobs ?? []).find((j) => j.process === "slitting" && !["done", "cancelled"].includes(j.status));

/** «۲۹ آذر»; the year only when it is not this one. */
export function dayLabel(iso: string): string {
  const [d, m, y] = jalaliLabel(iso).split(" ");
  return y === jalaliLabel(todayIso()).split(" ")[2] ? `${d} ${m}` : `${d} ${m} ${y}`;
}

/**
 * What is still to come, one phrase a part: «۲٬۰۰۰ رول تا ۲۹ آذر» and then
 * «۸۰۰ رول هنوز برنامه ندارد» — never the whole amount on the last day.
 */
export function partTexts(l: Line): { text: string; tone: string }[] {
  const several = l.parts.length > 1;
  return l.parts.map((p, i) => {
    const qty = `${fa(p.qty)} رول`;
    const day = p.date ? `${p.night ? "شب " : ""}${dayLabel(p.date)}` : "";
    let text: string;
    if (l.bought) text = p.date ? `${qty} سفارش داده شده، می‌رسد تا ${day}` : `${qty} سفارش داده شده، زمان رسیدن معلوم نیست`;
    else if (!p.planned) {
      const rest = `${qty}${several || l.progress.produced ? " دیگر" : ""}`;
      text = p.date ? `${rest} هنوز نوبت ندارد، قول تا ${day}` : `${rest} هنوز برنامه ندارد`;
    }
    else text = p.date ? `${several ? `پارت ${fa(i + 1)}: ` : ""}${qty} تا ${day}` : `${qty} در برنامه، بدون تاریخ`;
    return { text, tone: p.late ? "text-red-600" : p.planned && p.date ? "text-slate-700" : "text-amber-700" };
  });
}

/** The status phrase says no more than the parts under it. */
export const onlyParts = (l: Line): boolean =>
  l.parts.length > 0 && !l.todo.some((t) => t !== "make") && /^(تولید|سفارش داده شد|فقط|در برنامه)/.test(l.track_label);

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

/** The factory's row in a word: a job on the plan is not yet a job being made. */
const making = (l: Line): string => {
  const job = openJob(l);
  if (!job) return faDigits(l.track_label);
  if (job.produced || job.status === "running") return "در حال تولید";
  return l.parts.some((p) => !p.planned) ? "بخشی برنامه‌ریزی شده" : "برنامه‌ریزی شده";
};

export type FactoryStateKey = "ok" | "wait" | "ship" | "active" | "urgent" | "upstream" | "stopped";
export interface FactoryTone {
  key: FactoryStateKey;
  row: string;
  badge: string;
  label: string;
}

/**
 * What is late, and which promise. The day itself is not late, a priority is
 * not lateness, and rolls that have left are no longer awaited here.
 */
export function lateText(l: Line): string {
  if (["done", "rejected", "cancelled"].includes(l.stage)) return "";
  if (l.due_date && l.due_date < todayIso() && l.progress.shipped < l.rolls - l.qty_waived) return `موعد تحویل ${dayLabel(l.due_date)} گذشته`;
  const p = l.parts.find((x) => x.late);
  return p ? `موعد ${l.bought ? "رسیدن" : "تولید"} ${dayLabel(p.date!)} گذشته` : "";
}
export const isOverdue = (l: Line): boolean => !!lateText(l);

export function isFactoryUrgent(l: Line): boolean {
  if (["done", "rejected", "cancelled"].includes(l.stage)) return false;
  return l.priority !== "normal" || isOverdue(l);
}

const STAGE_WAIT: Record<string, string> = {
  draft: "پیش‌نویس",
  sales: "منتظر تأیید مدیر فروش",
  support: "منتظر تأیید پشتیبانی",
  ceo: "منتظر تأیید مدیرعامل",
  revision: "برگشته برای اصلاح",
};

/**
 * Colour-coded visual state for the factory / production manager:
 * green = OK / completed, amber = waiting on factory answer, indigo = ready to ship,
 * sky = in production, rose = urgent/overdue, violet = still with sales/support/CEO.
 */
export function factoryTone(l: Line): FactoryTone {
  if (l.stage === "done") {
    return {
      key: "ok",
      row: "bg-emerald-50/85 border-r-4 border-r-emerald-500 hover:bg-emerald-100/60",
      badge: "bg-emerald-600 text-white",
      label: "تکمیل‌شده ✓",
    };
  }
  if (l.stage === "rejected" || l.stage === "cancelled") {
    return {
      key: "stopped",
      row: "bg-slate-50/70 border-r-4 border-r-slate-300 opacity-75",
      badge: "bg-slate-200 text-slate-600",
      label: l.stage_label,
    };
  }
  const late = isOverdue(l);
  const urgent = l.priority !== "normal";
  if (l.todo.includes("supply")) {
    return {
      key: "wait",
      row: late || urgent
        ? "bg-rose-50/85 border-r-4 border-r-rose-500 hover:bg-rose-100/60"
        : "bg-amber-50/90 border-r-4 border-r-amber-500 hover:bg-amber-100/60",
      badge: late || urgent ? "bg-rose-600 text-white" : "bg-amber-500 text-white",
      label: late ? `${lateText(l)} · ${statusText(l)}` : urgent ? `${l.priority_label} · ${statusText(l)}` : statusText(l),
    };
  }
  if (l.todo.includes("ship")) {
    return {
      key: "ship",
      row: "bg-indigo-50/85 border-r-4 border-r-indigo-500 hover:bg-indigo-100/60",
      badge: "bg-indigo-600 text-white",
      label: "تأیید شده · آماده ارسال",
    };
  }
  if (l.stage === "execution") {
    const loads = (l.dispatches ?? []).filter((d) => d.status !== "cancelled");
    if (loads.some((d) => d.status === "shipped") && l.progress.to_produce <= l.progress.produced && !loads.some((d) => d.status === "ready") && !l.shortage) {
      return {
        key: "ok",
        row: "bg-teal-50/80 border-r-4 border-r-teal-500 hover:bg-teal-100/60",
        badge: "bg-teal-600 text-white",
        label: "ارسال شده · در انتظار تحویل",
      };
    }
    if (loads.some((d) => d.status === "ready" && d.release === "waiting") && l.progress.to_produce <= l.progress.produced) {
      return {
        key: "ok",
        row: "bg-emerald-50/60 border-r-4 border-r-emerald-400 hover:bg-emerald-100/50",
        badge: "bg-emerald-100 text-emerald-800 border border-emerald-300",
        label: l.progress.to_produce > 0 ? "تولید تکمیل · منتظر تأیید ارسال" : "آماده از انبار · منتظر تأیید ارسال",
      };
    }
    if (late) {
      return {
        key: "urgent",
        row: "bg-rose-50/75 border-r-4 border-r-rose-500 hover:bg-rose-100/50",
        badge: "bg-rose-600 text-white",
        label: lateText(l),
      };
    }
    return {
      key: "active",
      row: urgent
        ? "bg-rose-50/60 border-r-4 border-r-rose-400 hover:bg-rose-100/40"
        : "bg-sky-50/75 border-r-4 border-r-sky-500 hover:bg-sky-100/50",
      badge: "bg-sky-600 text-white",
      label: making(l),
    };
  }
  return {
    key: "upstream",
    row: "bg-slate-50/50 border-r-4 border-r-violet-300 hover:bg-slate-100/60",
    badge: "bg-violet-100 text-violet-800",
    label: STAGE_WAIT[l.stage] ?? l.stage_label,
  };
}

export function roleTone(l: Line, me?: Me | null): FactoryTone {
  if (me?.is_factory) return factoryTone(l);
  if (l.stage === "done") {
    return {
      key: "ok",
      row: "bg-emerald-50/85 border-r-4 border-r-emerald-500 hover:bg-emerald-100/60",
      badge: "bg-emerald-600 text-white",
      label: "تکمیل‌شده ✓",
    };
  }
  if (l.stage === "rejected" || l.stage === "cancelled") {
    return {
      key: "stopped",
      row: "bg-slate-50/75 border-r-4 border-r-red-300 opacity-75",
      badge: l.stage === "rejected" ? "bg-red-100 text-red-700" : "bg-slate-200 text-slate-600",
      label: l.stage_label,
    };
  }
  const late = isOverdue(l);
  const urgent = l.priority !== "normal";
  if (l.todo.some((t) => t !== "make")) {
    const t = l.todo.find((x) => x !== "make")!;
    if (t === "release" || t === "ship") {
      return {
        key: "ship",
        row: "bg-indigo-50/85 border-r-4 border-r-indigo-500 hover:bg-indigo-100/60",
        badge: "bg-indigo-600 text-white",
        label: TODO[t],
      };
    }
    if (t === "revise" || t === "shortage") {
      return {
        key: "wait",
        row: "bg-orange-50/90 border-r-4 border-r-orange-500 hover:bg-orange-100/60",
        badge: "bg-orange-600 text-white",
        label: TODO[t],
      };
    }
    return {
      key: "wait",
      row: late || urgent
        ? "bg-rose-50/85 border-r-4 border-r-rose-500 hover:bg-rose-100/60"
        : "bg-amber-50/90 border-r-4 border-r-amber-500 hover:bg-amber-100/60",
      badge: late || urgent ? "bg-rose-600 text-white" : "bg-amber-500 text-white",
      label: late ? `${lateText(l)} · ${statusText(l)}` : urgent ? `${l.priority_label} · ${statusText(l)}` : statusText(l),
    };
  }
  if (l.stage === "revision") {
    return {
      key: "wait",
      row: "bg-orange-50/55 border-r-4 border-r-orange-300 hover:bg-orange-50",
      badge: "bg-orange-100 text-orange-800",
      label: "در حال اصلاح",
    };
  }
  if (l.stage === "execution") {
    const loads = (l.dispatches ?? []).filter((d) => d.status !== "cancelled");
    if (loads.some((d) => d.status === "shipped") && !openJob(l) && !loads.some((d) => d.status === "ready") && !l.shortage) {
      return {
        key: "ok",
        row: "bg-teal-50/80 border-r-4 border-r-teal-500 hover:bg-teal-100/60",
        badge: "bg-teal-600 text-white",
        label: "ارسال شده · منتظر تحویل",
      };
    }
    const waitingFactory = !l.ready_by && (l.todo.includes("supply") || (l.jobs ?? []).some((j) => j.process === "slitting" && j.status === "queued"));
    if (waitingFactory) {
      return {
        key: "wait",
        row: late || urgent
          ? "bg-rose-50/80 border-r-4 border-r-rose-500 hover:bg-rose-100/60"
          : "bg-amber-50/85 border-r-4 border-r-amber-400 hover:bg-amber-100/60",
        badge: late || urgent ? "bg-rose-600 text-white" : "bg-amber-500 text-white",
        label: l.bought ? "منتظر پاسخ پشتیبانی" : "منتظر برنامه‌ریزی کارخانه",
      };
    }
    if (late) {
      return {
        key: "urgent",
        row: "bg-rose-50/75 border-r-4 border-r-rose-500 hover:bg-rose-100/50",
        badge: "bg-rose-600 text-white",
        label: lateText(l),
      };
    }
    return {
      key: "active",
      row: urgent
        ? "bg-rose-50/60 border-r-4 border-r-rose-400 hover:bg-rose-100/40"
        : "bg-sky-50/75 border-r-4 border-r-sky-500 hover:bg-sky-100/50",
      badge: "bg-sky-600 text-white",
      label: faDigits(l.track_label) || "در حال اجرا",
    };
  }
  return {
    key: "upstream",
    row: l.stage === "draft"
      ? "bg-slate-50/70 border-r-4 border-r-slate-300"
      : "bg-violet-50/45 border-r-4 border-r-violet-300 hover:bg-violet-50/80",
    badge: l.stage === "draft" ? "bg-slate-200 text-slate-700" : "bg-violet-100 text-violet-800",
    label: STAGE_WAIT[l.stage] ?? l.stage_label,
  };
}
