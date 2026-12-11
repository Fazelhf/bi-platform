import type { LedgerColumn, LedgerRow } from "@/api/sales2";

/**
 * How the مطالبات table is looked at: which rows (filters) and in what order
 * (sort). Pure functions over the rows the server sent, so changing a filter
 * is instant; the server still does the heavy part (the book, the date, the
 * ignore list, the search).
 */
export interface LedgerFilters {
  /** بدهکار (owes), بستانکار (paid ahead), or both. */
  side: "all" | "debit" | "credit";
  /** Smallest |مانده| shown, in ریال. */
  min: number;
  /** before = has «ماه های قبل»; old = anything older than three months; recent = only the last three. */
  age: "all" | "before" | "old" | "recent";
  /** Against finance's «گزارش وصولی». */
  finance: "all" | "same" | "diff" | "missing";
  /** A marketer's name; "" = all, "—" = none written. */
  marketer: string;
  crm: "all" | "linked" | "unlinked" | "doubt";
  /** Only parties with something in دفتر اصلی's 12/008/001. */
  only001: boolean;
  /** Only parties finance has corrected (اصلاح حسابدار). */
  adjusted: boolean;
  /** Only parties with something open in this month column («before» = ماه های قبل). */
  bucket: string;
}

export const NO_FILTERS: LedgerFilters = {
  side: "all", min: 0, age: "all", finance: "all", marketer: "", crm: "all", only001: false,
  adjusted: false, bucket: "",
};

export type SortKey =
  | "name" | "code" | "oldest_open" | "last_date" | "prepayment" | "balance" | "manual" | "diff" | `b:${string}`;
export type SortDir = "asc" | "desc";

export const MIN_STEPS = [0, 100e6, 1e9, 5e9, 10e9, 50e9, 100e9];

const num = (v: string | null | undefined) => Number(v ?? 0);

/**
 * The marketer as one name. Finance writes «بدون پورسانت», «بازاریاب بدون
 * پورسانت» or «-» where there is none — the same as leaving it empty, so all
 * of them are "" here — and «آقای بهشتی- بدون پورسانت» for آقای بهشتی with no
 * commission on that party: still آقای بهشتی.
 */
export function marketerOf(r: Pick<LedgerRow, "marketer">): string {
  const m = (r.marketer || "")
    .replace(/بدون\s*(پورسانت|بازاریاب)/g, " ")
    .replace(/(^|\s)(بازاریاب|ندارد|و)(?=\s|$)/g, " ")
    .replace(/ـ/g, "")
    .replace(/[-–—_.,،:]+|^0$/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return m;
}

/**
 * The computed balance less finance's figure; null when finance has none.
 * Finance's figure is the whole account, so a party with something set aside
 * is compared on its whole balance.
 */
export function financeDiff(r: LedgerRow): number | null {
  if (r.manual_balance === null || !r.has_ledger) return null;
  return num(r.ignored ? r.prior_balance : r.balance) - num(r.manual_balance);
}

/** What is left in the months older than the latest three («ماه های قبل» included). */
export function oldAmount(r: LedgerRow, cols: LedgerColumn[]): number {
  return cols.slice(0, Math.max(0, cols.length - 3)).reduce((s, c) => s + num(r.buckets[c.key]), 0);
}

export function activeCount(f: LedgerFilters): number {
  return (Object.keys(NO_FILTERS) as (keyof LedgerFilters)[]).filter((k) => f[k] !== NO_FILTERS[k]).length;
}

export function applyFilters(rows: LedgerRow[], f: LedgerFilters, cols: LedgerColumn[], financeAsOf: string | null) {
  return rows.filter((r) => {
    const b = num(r.balance);
    if (f.side === "debit" && b <= 0) return false;
    if (f.side === "credit" && b >= 0) return false;
    if (f.min && Math.abs(b) < f.min) return false;
    if (f.age !== "all") {
      const old = oldAmount(r, cols);
      if (f.age === "before" && num(r.buckets.before) <= 0) return false;
      if (f.age === "old" && old <= 0) return false;
      if (f.age === "recent" && (old > 0 || b <= 0)) return false;
    }
    if (f.finance !== "all" && financeAsOf) {
      const d = financeDiff(r);
      if (f.finance === "same" && (d === null || Math.abs(d) >= 1)) return false;
      if (f.finance === "diff" && (d === null || Math.abs(d) < 1)) return false;
      if (f.finance === "missing" && (r.manual_balance !== null || b <= 0)) return false;
    }
    if (f.marketer) {
      const m = marketerOf(r);
      if (f.marketer === "—" ? m !== "" : m !== f.marketer) return false;
    }
    if (f.crm === "linked" && !r.customer) return false;
    if (f.crm === "unlinked" && r.customer) return false;
    if (f.crm === "doubt" && !r.link_doubt) return false;
    if (f.only001 && !r.account_codes.includes("12/008/001")) return false;
    if (f.adjusted && !r.adjustments?.length) return false;
    if (f.bucket && num(r.buckets[f.bucket]) <= 0) return false;
    return true;
  });
}

function sortValue(r: LedgerRow, key: SortKey): number | string {
  switch (key) {
    case "name": return r.name;
    case "code": return Number(r.code) || r.code;
    case "oldest_open": return r.oldest_open ?? "";
    case "last_date": return r.last_date ?? "";
    case "prepayment": return num(r.prepayment);
    case "balance": return num(r.balance);
    case "manual": return r.manual_balance === null ? Number.NEGATIVE_INFINITY : num(r.manual_balance);
    case "diff": { const d = financeDiff(r); return d === null ? Number.NEGATIVE_INFINITY : Math.abs(d); }
    default: return num(r.buckets[key.slice(2)]);
  }
}

export function sortRows(rows: LedgerRow[], key: SortKey, dir: SortDir): LedgerRow[] {
  const sign = dir === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = sortValue(a, key);
    const y = sortValue(b, key);
    // Empty dates and missing figures always last, whichever way.
    const xe = x === "" || x === Number.NEGATIVE_INFINITY;
    const ye = y === "" || y === Number.NEGATIVE_INFINITY;
    if (xe !== ye) return xe ? 1 : -1;
    const c = typeof x === "string" || typeof y === "string"
      ? String(x).localeCompare(String(y), "fa")
      : (x as number) - (y as number);
    return c * sign || a.name.localeCompare(b.name, "fa");
  });
}

/** Footer sums over the rows on screen. */
export function totalsOf(rows: LedgerRow[], cols: LedgerColumn[]) {
  const sum = (pick: (r: LedgerRow) => number) => rows.reduce((s, r) => s + pick(r), 0);
  return {
    buckets: Object.fromEntries(cols.map((c) => [c.key, sum((r) => num(r.buckets[c.key]))])) as Record<string, number>,
    prepayment: sum((r) => num(r.prepayment)),
    balance: sum((r) => num(r.balance)),
    manual: sum((r) => num(r.manual_balance)),
    main: sum((r) => num(r.by_book.main)),
    second: sum((r) => num(r.by_book.second)),
    old: sum((r) => oldAmount(r, cols)),
  };
}

const STORE = "sales2.ledger.view.v1";

export interface SavedView { filters: LedgerFilters; sortKey: SortKey; sortDir: SortDir; months: number }

export function loadView(): Partial<SavedView> {
  try {
    return JSON.parse(localStorage.getItem(STORE) || "{}");
  } catch {
    return {};
  }
}

export function saveView(v: SavedView) {
  try {
    localStorage.setItem(STORE, JSON.stringify(v));
  } catch {
    /* private mode: the view just isn't remembered */
  }
}
