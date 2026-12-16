export interface Period {
  id: number;
  jalali_year: number;
  jalali_month: number;
  label: string;
  has_data?: boolean;
  /** Periods form a tree: month → week (→ day later). */
  kind?: "month" | "week" | "day";
  seq?: number;
  code?: string;
  start_date?: string;
  end_date?: string;
  days?: number;
  parent?: number | null;
}

/** One week of a month plus how far its data entry has got. */
export type EntryState = "empty" | "draft" | "submitted" | "approved";

/** One day of a week, present only when that week is entered day by day. */
export interface DaySlot {
  id: number;
  seq: number;
  label: string;
  date: string | null;
  jalali_day: number | null;
  state: EntryState;
}

export interface WeekSlot {
  id: number;
  seq: number;
  label: string;
  days: number;
  state: EntryState;
  /** Empty unless this week is split into days. */
  day_periods: DaySlot[];
}

/** One day in the month calendar. `week_seq` is null before a month is split. */
export interface CalendarDay {
  day: number;
  weekday: number; // 0 = شنبه
  weekday_fa: string;
  gregorian: string;
  week_seq: number | null;
}

export interface MonthCalendar {
  month_label: string;
  total_days: number;
  days: CalendarDay[];
  weeks: { seq: number; label: string; days: number; first_day: number | null; last_day: number | null }[];
}

/** Independent proof that the weeks add up to the month. */
export interface Reconciliation {
  month_total: string;
  weeks_total: string;
  difference: string;
  balanced: boolean;
  month_holds_own_figures: boolean;
  weeks: { seq: number; label: string; revenue: string }[];
  /** Week-vs-days check, present only where a week is entered daily. */
  day_checks: {
    week_seq: number;
    week_label: string;
    week_total: string;
    days_total: string;
    difference: string;
    balanced: boolean;
    day_count: number;
  }[];
}

/** What `/sales/periods/<id>/weeks/` returns — drives the progress strip. */
export interface MonthProgress {
  period: Period;
  /** The grain of the section asked about (month / week / day), when one was. */
  grain?: "month" | "week" | "day" | null;
  weeks: WeekSlot[];
  entered: number;
  total: number;
  complete: boolean;
  as_of: string | null;
  elapsed_days: number;
  total_days: number;
  /** Share of the month covered so far — targets are pro-rated by this. */
  elapsed_ratio: number;
  calendar: MonthCalendar;
  reconciliation: Reconciliation;
}

/** The default month a dashboard opens on: the latest month that has data,
 *  falling back to the latest month overall. Assumes ascending order. */
export function defaultPeriodId(periods: Period[]): number | null {
  if (!periods.length) return null;
  const withData = periods.filter((p) => p.has_data);
  if (withData.length) return withData[withData.length - 1].id;
  // Nothing entered yet: the current month, not the last row of the table —
  // that is اسفند, months away, with no weeks to pick and every figure ۰.
  return currentPeriodId(periods);
}

/**
 * The month a ledger should open on: the newest one that has actually begun.
 *
 * `defaultPeriodId` above keys off `has_data`, which the periods endpoint
 * fills in from *sales* figures — right for a sales dashboard, wrong for
 * cash, where a month can be full of movements and still report false.
 * Taking the last row instead is worse: the period table runs to the end of
 * the Jalali year, so it lands on اسفند, months away, and every total on the
 * page reads zero over «حرکتی ثبت نشده است».
 *
 * Assumes ascending order, and falls back to the newest month when none of
 * them carry a start date.
 */
export function currentPeriodId(periods: Period[]): number | null {
  if (!periods.length) return null;
  const today = new Date().toISOString().slice(0, 10);
  const started = periods.filter((p) => p.start_date && p.start_date <= today);
  if (started.length) return started[started.length - 1].id;
  // Months without dates (older rows): match today's Jalali month directly.
  const parts = new Intl.DateTimeFormat("en-US-u-ca-persian", { year: "numeric", month: "numeric" })
    .formatToParts(new Date());
  const y = Number(parts.find((x) => x.type === "year")?.value);
  const m = Number(parts.find((x) => x.type === "month")?.value);
  const thisMonth = periods.filter((p) => p.jalali_year < y || (p.jalali_year === y && p.jalali_month <= m));
  return (thisMonth.length ? thisMonth : periods)[(thisMonth.length ? thisMonth : periods).length - 1].id;
}

/** Mirrors `accounts.Department` on the server. Keep the two in step. */
export type Department =
  | ""
  | "production"
  | "support"
  | "sales_org"
  | "sales_team"
  | "sales_b2b"
  | "finance"
  | "commercial";

export interface AppNotification {
  id: number;
  actor_name: string;
  /** submitted / approved / rejected / revision, or an اتوماسیون event (apps/office/notify.py). */
  verb: string;
  message: string;
  target_label: string;
  target_id: string;
  /**
   * Where clicking it goes, decided by the server because the destination
   * depends on the reader's role — null when the notice has no page of its own
   * (an announcement), and the bell then shows the message itself.
   */
  link: {
    name: string;
    params?: Record<string, string | number>;
    query?: Record<string, string>;
  } | null;
  is_read: boolean;
  created_at: string;
}

export interface AuditEntry {
  id: number;
  username: string;
  display_name: string;
  action: string;
  model_label: string;
  object_id: string;
  object_repr: string;
  changes: Record<string, { before: string | null; after: string | null }>;
  created_at: string;
}

export interface Formula {
  id: number;
  kpi: number;
  kpi_code: string;
  kpi_name_fa: string;
  domain: string;
  slot: "actual" | "target" | "ideal";
  version: number;
  expression: string;
  note: string;
  is_active: boolean;
  created_by_name: string;
  created_at: string;
}

export interface KpiDefinition {
  id: number;
  code: string;
  name_fa: string;
  name_en: string;
  domain: string;
  unit: string;
  direction: string;
  formula_note: string;
}

export interface UserRow {
  id: number;
  username: string;
  display_name_fa: string;
  role: string;
  department: Department;
  is_active: boolean;
  is_superuser: boolean;
  last_login: string | null;
  phone: string;
  /** Admins may untick this (lost phone); only the user can tick it. */
  two_factor_enabled: boolean;
}

export interface Me {
  /** The account's own id — served so the client never has to guess it. */
  id: number;
  avatar_image?: string;
  /** Sent to مدیر سامانه only. */
  signature_image?: string;
  signature_active?: boolean;
  username: string;
  display_name_fa: string;
  job_title_fa: string;
  initials: string;
  avatar_color: string;
  role: "admin" | "executive" | "manager" | "operator" | "viewer";
  department: Department;
  is_superuser: boolean;
  can_enter_data: boolean;
  can_approve: boolean;
  /** Two-step login is on **and** a phone number is on file. */
  two_factor_enabled: boolean;
  /** Set by the server: may this account open the Admin Panel? */
  is_admin_panel_user?: boolean;
  /** Reads every section (not CRM): the CEO and the finance manager. */
  reads_company?: boolean;
  /** Which sidebar modules are open for this account (apps.accounts.modules). */
  modules?: Record<string, boolean>;
  /** Modules a setting opened beyond the account's usual rule. */
  modules_granted?: string[];
  /** May set who opens which module (تنظیمات › دسترسی‌ها). */
  can_manage_modules?: boolean;
  /**
   * Install-wide display unit. Served on `me` rather than read from the
   * finance settings endpoint, which only the finance department may call —
   * every other section used to render its money with the default divisor.
   */
  unit?: "rial" | "toman";
  unit_label?: string;
  unit_divisor?: number;
}

/** The one-time-code screen: what the server tells the client to show. */
export interface OtpChallenge {
  otp_required: true;
  challenge: string;
  phone_masked: string;
  expires_in: number;
  resend_in: number;
  sends_left: number;
}

export interface TwoFactorStatus {
  enabled: boolean;
  phone: string;
  phone_masked: string;
  /** False when the server has no SMS credentials — enrolling would fail. */
  sms_configured: boolean;
  enabled_at: string | null;
}

export interface KpiResult {
  id: number;
  period: number;
  kpi_code: string;
  kpi_name_fa: string;
  kpi_name_en: string;
  unit: string;
  direction: "higher" | "lower";
  scope: "company" | "team" | "employee";
  scope_id: number | null;
  scope_label: string;
  actual: string | null;
  target: string | null;
  ideal: string | null;
  deviation: string | null;
  efficiency_pct: string | null;
}

export interface DashboardSummary {
  period: Period;
  kpis: KpiResult[];
  team_revenue: { scope_label: string; actual: number }[];
  province_sales: { province__name_fa: string; sales: number; target: number }[];
  collections: { bank__name_fa: string; amount: number }[];
  leaderboard: { scope_label: string; actual: number }[];
}

export interface SalesMonthly {
  id: number;
  period: number;
  period_label: string;
  employee: number;
  employee_name: string;
  revenue_rial: string;
  invoice_count: number;
  active_customers: number;
  new_customers: number;
  profit_rial: string;
  cost_rial: string;
  target_rial: string;
  calls: number;
  status: "draft" | "submitted" | "approved" | "rejected" | "needs_revision";
  updated_at: string;
}

// ---------------- Production ----------------
export interface ProductionRow {
  id: number;
  period: number;
  period_label: string;
  machine: number;
  machine_name: string;
  machine_kind: "cutting" | "print";
  shift?: "day" | "night";
  active_shifts: string;
  output_units: string;
  actual_journal?: string;
  actual_pos?: string;
  actual_receipt?: string;
  total_actual_output?: string;
  weighted_equivalent?: string;
  waste_kg?: string;
  waste_pct?: string;
  repair_count: string;
  downtime_breakdown_hours?: string;
  downtime_sizechange_hours?: string;
  downtime_nowork_hours?: string;
  total_downtime_hours?: string;
  status: "draft" | "submitted" | "approved" | "rejected" | "needs_revision";
  updated_at: string;
}

export interface ProductionDashboard {
  period: Period;
  kpis: KpiResult[];
  machine_kpis: KpiResult[];
  machines: {
    machine__name_fa: string;
    machine__kind: string;
    active_shifts: number;
    output_units: number;
    actual_journal?: number;
    actual_pos?: number;
    actual_receipt?: number;
    total_actual_output?: number;
    weighted_equivalent?: number;
    waste_kg?: number;
    waste_pct: number;
    downtime_breakdown_hours?: number;
    downtime_sizechange_hours?: number;
    downtime_nowork_hours?: number;
    total_downtime_hours?: number;
    repair_count?: number;
  }[];
  /** Day against night across the whole input form. */
  shift_summary: {
    shift: "day" | "night";
    label: string;
    index_output: number;
    journal: number;
    pos: number;
    receipt: number;
    actual_total: number;
    weighted_equivalent?: number;
    waste_kg?: number;
    waste_pct?: number;
    active_shifts: number;
    /** Hours, and as a share of the shifts' hours (8 to a shift). */
    downtime: number;
    downtime_pct?: number;
    /** The shifts downtime is a share of. */
    shifts?: number;
    print_area: number;
    cost: number;
    revenue: number;
    headcount: number;
  }[];
  shifts_by_machine: {
    machine__name_fa: string;
    machine__sort_order: number;
    shift: "day" | "night";
    output_units: number;
    actual_journal: number;
    actual_pos: number;
    actual_receipt: number;
    active_shifts: number;
  }[];
  costs: { category__name_fa: string; amount: number }[];
  other_cost_notes: { shift: "day" | "night"; shift_label: string; description: string; amount_rial: number }[];
  line_notes: {
    machine: string; kind: "cutting" | "print"; shift: "day" | "night"; shift_label: string;
    period_label: string; description: string; print_design: string;
  }[];
  revenue: {
    product: string; unit: string; piece_rate_rial: number;
    quantity: number; amount: number; day: number; night: number;
  }[];
  print_colors: { color_count: number; length_m: number; area_sqm: number }[];
  days_in_month: number;
  financials: { revenue: number; cost: number; net: number; cost_recorded?: boolean };
}

// ---------------- Cross-domain executive overview ----------------
interface Completeness {
  total: number;
  approved: number;
  complete: boolean;
  /** False when nothing was entered at all — not the same as «ناقص». */
  has_data?: boolean;
}

export interface ExecutiveOverview {
  period: Period;
  sales_team: { kpis: KpiResult[]; revenue: number };
  sales_org: { kpis: KpiResult[]; revenue: number };
  sales_b2b: { kpis: KpiResult[]; revenue: number };
  sales_completeness: Completeness;
  production: {
    kpis: KpiResult[];
    output: number | null;
    cost: number;
    piece_rate_revenue: number;
    completeness: Completeness;
  };
  combined: {
    total_sales_revenue: number;
    sales_team_revenue: number;
    sales_org_revenue: number;
    sales_b2b_revenue: number;
    internal_piece_rate_revenue: number;
    production_cost: number;
    production_margin: number;
    note: string;
  };
}
