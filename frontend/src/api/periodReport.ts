/**
 * Range reporting — a span of months next to the span before it.
 *
 * Money comes back as strings (the API keeps Rial figures exact); percentages
 * come back as numbers or `null`, where null means "no base to compare
 * against" rather than zero.
 */
import api from "./client";

export interface PeriodRef {
  id: number;
  label: string;
}

/** Every measure a channel records, plus the ratios derived from them. */
export interface Measures {
  sales_rial: string;
  profit_rial: string;
  cost_rial: string;
  invoice_count: number;
  calls: number;
  new_customers: number;
  active_customers: number;
  collected_rial: string;
  receivables_rial: string;
  quantity_ton: string;
  inquiries_rial: string;
  proforma_issued_rial: string;
  proforma_cancelled_rial: string;
  won_invoices_rial: string;
  target_rial: string;
  achievement_pct: number | null;
  margin_pct: number | null;
  cost_to_sales_pct: number | null;
  collection_pct: number | null;
  call_conversion_pct: number | null;
  cancel_pct: number | null;
  quote_to_sale_pct: number | null;
  avg_invoice_rial: number | null;
  price_per_ton_rial: number | null;
  share_pct: number | null;
}

export interface PeriodReportRow extends Measures {
  employee_id: number;
  name: string;
  team: string;
  prev_sales_rial: string | null;
  prev_profit_rial: string | null;
  growth_pct: number | null;
  profit_growth_pct: number | null;
  /** Sales per month of the range, in range order. */
  months: string[];
}

export interface PeriodReportTotals extends Measures {
  prev_sales_rial: string | null;
  growth_pct: number | null;
  gap_to_target_rial: string;
  people: number;
}

export interface ComparisonRow {
  key: string;
  label: string;
  kind: "money" | "count" | "decimal" | "pct";
  /** Strings for money and counts; numbers (or null) for "pct". */
  now: string | number | null;
  prev: string | number | null;
  change: string | number | null;
  growth_pct: number | null;
}

export interface TeamRow {
  name: string;
  people: number;
  sales_rial: string;
  target_rial: string;
  profit_rial: string;
  invoice_count: number;
  new_customers: number;
  achievement_pct: number | null;
  margin_pct: number | null;
  share_pct: number | null;
  prev_sales_rial: string | null;
  growth_pct: number | null;
}

export interface Insight {
  tone: "good" | "warn" | "bad" | "info";
  text: string;
}

export interface ProvinceRow {
  province_id: number;
  name: string;
  sales_rial: string;
  target_rial: string;
  achievement_pct: number | null;
  share_pct: number | null;
  prev_sales_rial: string | null;
  growth_pct: number | null;
}

export interface CustomerGroupRow {
  group_id: number;
  name: string;
  sales_rial: string;
  profit_rial: string;
  invoice_count: number;
  share_pct: number | null;
  margin_pct: number | null;
  prev_sales_rial: string | null;
  growth_pct: number | null;
}

export interface MonthlyRow extends Measures {
  period_id: number;
  label: string;
  cumulative_sales_rial: string;
  cumulative_target_rial: string;
  cumulative_achievement_pct: number | null;
}

export interface PeriodReport {
  channel: string;
  /** "own" — a کارشناس's report on themselves. */
  scope: "own" | "channel";
  employee: string | null;
  range: { from: PeriodRef; to: PeriodRef; months: PeriodRef[]; length: number };
  previous_range: {
    comparable: boolean;
    from: PeriodRef | null;
    to: PeriodRef | null;
    note: string | null;
  };
  rows: PeriodReportRow[];
  totals: PeriodReportTotals;
  comparison: ComparisonRow[];
  pending: { rows: number; sales_rial: string; submitted: number };
  insights: Insight[];
  teams: TeamRow[];
  provinces: ProvinceRow[];
  customer_groups: CustomerGroupRow[];
  monthly: MonthlyRow[];
}

export interface PeriodPresets {
  year: number;
  years: number[];
  months: { id: number; label: string; jalali_month: number; has_data: boolean }[];
  presets: {
    key: string;
    label: string;
    from: number;
    to: number;
    from_label: string;
    to_label: string;
    /** Whether any month in the span holds figures for this channel. */
    has_data: boolean;
  }[];
}

export const periodReportApi = {
  async presets(channel: string, year?: number): Promise<PeriodPresets> {
    const { data } = await api.get("/sales/period-presets/", {
      params: { channel, year },
    });
    return data;
  },
  async report(from: number, to: number, channel: string): Promise<PeriodReport> {
    const { data } = await api.get("/sales/period-report/", {
      params: { from, to, channel },
    });
    return data;
  },
  /** The same report as an .xlsx: { blob, filename }. */
  async excel(from: number, to: number, channel: string): Promise<{ blob: Blob; name: string }> {
    const res = await api.get("/sales/period-report/", {
      params: { from, to, channel, export: "xlsx" },
      responseType: "blob",
    });
    const disp = res.headers["content-disposition"] ?? "";
    const match = /filename*=UTF-8''([^;]+)/.exec(disp);
    return { blob: res.data as Blob, name: match ? decodeURIComponent(match[1]) : "period-report.xlsx" };
  },
};
