import api from "./client";

/**
 * CRM API surface.
 *
 * The important type here is `Drill`: every aggregate row a report returns
 * carries one, and it is literally the query that reproduces the records
 * behind that number. The UI never reconstructs a filter by hand — it just
 * posts the drill back, which is why a drawer can never disagree with the
 * chart that opened it.
 */
export interface Drill {
  kind: "deals" | "customers" | "activities" | "feedback" | "invoices" | "tasks" | null;
  params: Record<string, string | number>;
}

export interface ReportRow {
  id: number | string | null;
  label: string;
  drill?: Drill;
  breakdown?: Record<string, { count: number; amount: number }>;
  [measure: string]: any;
}

/** A report's table layout, defined once on the server (apps.crm.reports.REPORT_COLUMNS). */
export interface ReportColumn {
  k: string;
  label: string;
  f: "rial" | "count" | "pct" | "days" | "text";
  total?: boolean;
}

export interface ReportData {
  key: string;
  axis: string;
  title: string;
  axes: string[];
  rows: ReportRow[];
  totals: Record<string, number>;
  chronological: boolean;
  stacks?: string[];
  /** One line above the chart, e.g. the Pareto line of «مشتریان و وفاداری». */
  headline?: string;
  kinds?: { code: string; label: string }[];
  axis_labels: Record<string, string>;
  /** The table layout, from the server — the export uses the same list. */
  columns: ReportColumn[];
  axis_label: string;
  window: { start: string | null; end: string | null };
}

export interface DashCard {
  key: string;
  label: string;
  value: number;
  unit: "count" | "rial" | "percent" | "days";
  sub?: Record<string, number> | null;
  /** The same figure one window earlier; null for a snapshot with no past. */
  prev?: number | null;
  drill?: Drill | null;
}

/** فروش جغرافیایی — one province on the country map. */
export interface GeoProvinceRow extends ReportRow {
  id: number;
  amount: number;
  count: number;
  customers: number;
  customer_base: number;
  target: number;
  achievement_pct: number;
  share_pct: number;
  owner_label: string;
  managers: GeoPerson[];
  experts: GeoPerson[];
}

export interface GeoPerson { id: number; name: string; channel?: string; channel_label?: string }

/** Four cut points between five colour classes, per map metric (server-side). */
export interface GeoScale { amount: number[]; customers: number[]; achievement: number[] }

export interface GeoZoneRow {
  id: number;
  code: string;
  label: string;
  is_default: boolean;
  has_geometry: boolean;
  amount: number;
  count: number;
  buyers: number;
  customer_base: number;
  share_pct: number;
  managers: GeoPerson[];
  experts: GeoPerson[];
  drill: Drill;
}

export interface GeoOverview {
  scale: GeoScale;
  scale_with_tehran: GeoScale;
  tehran: {
    province_id: number;
    rows: GeoZoneRow[];
    total: number;
    unzoned_customers: number;
    default_zone: string;
    scale: { amount: number[]; customers: number[] };
  } | null;
  rows: GeoProvinceRow[];
  total: number;
  unplaced: { count: number; amount: number };
  window: { start: string | null; end: string | null };
}

export interface GeoCustomer {
  id: number;
  label: string;
  city: string;
  status: string;
  owner: string;
  group: string;
  amount: number;
  count: number;
  unsettled: number;
  last_purchase: string | null;
  last_activity: string | null;
}

/** One province, zoomed in. */
export interface GeoProvince {
  id: number;
  label: string;
  amount: number;
  prev_amount: number | null;
  count: number;
  unsettled: number;
  buyers: number;
  customer_base: number;
  target: number;
  trend: ReportRow[];
  customers: GeoCustomer[];
  cities: { label: string; amount: number; buyers: number }[];
  products: { label: string; amount: number; quantity: number }[];
  recent: {
    id: number; number: string; kind: string; date: string;
    customer_id: number | null; customer: string; amount: number; unsettled: number;
  }[];
  reps: { id: number | null; label: string; amount: number; assigned: boolean }[];
  managers: GeoPerson[];
  experts: GeoPerson[];
  drill: Drill;
  window: { start: string | null; end: string | null };
}

export interface CrmDashboard {
  cards: DashCard[];
  top_sellers: ReportRow[];
  funnel: ReportRow[];
  lost_reasons: ReportRow[];
  activities_by_kind: ReportRow[];
  top_active: ReportRow[];
  sources: ReportRow[];
  by_group: ReportRow[];
  /** From آرپا's invoice lines. */
  product_groups: ReportRow[];
  top_products: ReportRow[];
  paper_mix: ReportRow[];
  print_mix: ReportRow[];
  collection: ReportRow[];
  trend: ReportRow[];
  incoming_trend: ReportRow[];
  new_customers_by_user: ReportRow[];
  satisfaction: ReportRow[];
  provinces: ReportRow[];
  window: { start: string | null; end: string | null };
  comparison?: { start: string | null; end: string | null };
}

export interface Deal {
  id: number;
  code: string;
  title: string;
  customer: number | null;
  customer_name: string;
  /** آرپا's party code; the customer is attached once the party is matched. */
  party_code: string;
  awaiting_match: boolean;
  owner: number | null;
  owner_name: string;
  stage: number | null;
  stage_name: string;
  status: "open" | "won" | "lost";
  status_display: string;
  province_name: string;
  province_id?: number | null;
  group_name: string;
  source_name: string;
  reason_name: string;
  lost_note: string;
  amount_rial: string;
  cost_rial: string;
  profit_rial: string;
  discount_rial: string;
  shipping_cost_rial: string;
  other_cost_rial: string;
  margin_pct: number | null;
  age_days: number;
  /** Days since the last activity on it — the pipeline board sends this. */
  idle_days?: number | null;
  opened_at: string;
  opened_jalali: string;
  closed_at: string | null;
  closed_jalali: string;
  expected_close_date: string | null;
  /** «اقدام بعدی + تاریخ» — the earliest open کار; null on a closed deal. */
  next_action?: { missing: true } | { missing: false; id: number; title: string; due_at: string; due_jalali: string; overdue: boolean } | null;
  items?: DealItem[];
  channel?: string;
  /** B2B tender detail (deal page and form only). */
  tender_channel?: "" | "system" | "direct";
  tender_rank?: number | null;
  competitor?: string;
  competitor_unit_price_rial?: string | null;
  probability_pct?: number | null;
  /** The آرپا invoice lines behind a deal made from an invoice. */
  invoice_lines?: {
    invoice: string; category: string; name: string; group: string; quantity: number; unit: string;
    price: number; amount: number; net: number; paper: string; print: string; carton: string;
    warehouse: string; width: number | null; length: number | null; note: string;
  }[];
}

export interface DealItem {
  id: number;
  product: number;
  product_name: string;
  unit: string;
  quantity: string;
  unit_price_rial: string;
  unit_cost_rial: string;
  discount_pct: string;
  line_total: string;
  line_cost: string;
  line_profit: string;
  margin_pct: number | null;
}

export interface CrmCustomer {
  id: number;
  code: string;
  name_fa: string;
  kind: string;
  status: string;
  status_display: string;
  group_name: string;
  province_name: string;
  owner: number | null;
  owner_name: string;
  source_name: string;
  contact_name: string;
  phone: string;
  mobile: string;
  city: string;
  first_contact_jalali: string;
  first_won_jalali: string;
  last_activity_at: string | null;
  stats?: Record<string, number>;
  /** The 360° extras — only the detail endpoint sends these. */
  insights?: CustomerInsights;
}

export interface TerritoryRow {
  id: number;
  province: number;
  province_name: string;
  zone: number | null;
  zone_name: string;
  channel: string;
  employee: number;
  employee_name: string;
  role: "manager" | "expert";
}

export interface CustomerGroupRow {
  id: number;
  code: string;
  name_fa: string;
  color: string;
  is_system: boolean;
  customer_count: number;
  /** The owning book; blank = shared by every book. */
  channel: string;
  channel_display: string;
  /** Its customers per book, across all books. */
  by_book: { channel: string; label: string; count: number }[];
  /** Whether this account may rename / move / delete it. */
  editable: boolean;
}

export interface CustomerMergeRecord {
  id: number;
  at: string;
  at_jalali: string;
  by: string;
  survivor: { id: number; name_fa: string };
  absorbed: { id: number; name_fa: string; code: string };
  moved: Record<string, number>;
  before: { survivor: Record<string, any>; absorbed: Record<string, any> };
}

export interface CrmConfig {
  fuzzy_threshold: number;
  match_phone: boolean;
  queue_on_import: boolean;
}

/** What a merge carried, in the words the screens use. */
export const MOVED_LABELS: Record<string, string> = {
  deals: "معامله", activities: "فعالیت", tasks: "کار", feedback: "بازخورد",
  invoices: "فاکتور", external_refs: "کد آرپا/دیدار/تیم‌یار", sales2_documents: "سند فروش",
  sales2_receipts: "دریافت", ledger_accounts: "حساب دفتری", sales2_account: "حساب اعتباری",
  tags: "برچسب", merged_from: "ادغام قبلی",
};

export interface CustomerInsights {
  invoiced: number;
  invoice_count: number;
  unsettled: number;
  overdue_debt: number;
  last_invoice: string;
  days_quiet: number | null;
  days_since_buy: number | null;
  active_months: number;
  series: { label: string; won: number; invoiced: number }[];
  health: { score: number; label: string; reasons: { tone: "good" | "warn" | "bad"; text: string }[] };
  tasks: CrmTask[];
  invoices: CrmInvoice[];
  /** What the customer bought, per آرپا product code (invoice lines). */
  products: {
    code: string; name: string; group: string; unit: string; quantity: number; amount: number;
    invoices: number; avg_price: number; last_price: number; last: string; paper: string; print: string;
  }[];
}

export interface CrmActivity {
  id: number;
  kind: string;
  kind_display: string;
  customer: number;
  customer_name: string;
  deal: number | null;
  deal_title: string;
  owner_name: string;
  at: string;
  at_jalali: string;
  duration_min: number;
  result: string;
  result_display: string;
  note: string;
}

export interface CrmMonth {
  key: string;
  label: string;
  year: number;
  month: number;
  date_from: string;
  date_to: string;
}

export interface CrmOptions {
  /** Jalali months, newest first — computed server-side so the calendar
   *  conversion exists in exactly one implementation. */
  months: CrmMonth[];
  /** Sample rows from `seed_crm_sample` are loaded; every screen says so. */
  sample_data?: boolean;
  provinces: { id: number; name_fa: string }[];
  /** `active` false: owns old records but is no longer on the sales roster —
   *  kept as a label, never offered as a new owner. */
  employees: { id: number; name: string; team: string; active?: boolean }[];
  zones: { id: number; name_fa: string; province: number; channel: string; is_default: boolean }[];
  groups: { id: number; name_fa: string }[];
  sources: { id: number; name_fa: string }[];
  reasons: { id: number; name_fa: string; is_controllable: boolean }[];
  /** `channel` blank = the shared pipeline; set = that book's own (B2B). */
  stages: { id: number; name_fa: string; kind: string; order: number; probability_pct: number; channel: string; channel_display: string }[];
  products: { id: number; name_fa: string; unit: string; list_price_rial: string }[];
  tags: { id: number; name_fa: string; color: string }[];
  activity_kinds: { code: string; label: string }[];
  activity_results: { code: string; label: string }[];
}

/** The open pipeline's weighted value by expected close month. */
export interface ForecastBucket {
  key: "overdue" | "this" | "next" | "later" | "none";
  label: string;
  count: number;
  amount: number;
  weighted: number;
}

export interface PipelineColumn {
  id: number;
  name_fa: string;
  kind: string;
  order: number;
  probability_pct: number;
  count: number;
  amount: number;
  weighted: number;
  deals: Deal[];
}

type Params = Record<string, any>;

/** Strip empty values so an unset filter never narrows a query by accident. */
function clean(p: Params = {}): Params {
  const out: Params = {};
  for (const [k, v] of Object.entries(p)) {
    if (v !== "" && v !== null && v !== undefined && v !== "all") out[k] = v;
  }
  return out;
}

export interface CrmMe {
  /** False for anyone outside فروش همکار — the UI hides every create/edit
   *  affordance rather than letting them fill a form and hit a 403. */
  can_edit: boolean;
  employee: number | null;
  employee_name: string;
  team: string;
  /** Supervises a team: sees everyone's records, may enter on their behalf. */
  is_manager: boolean;
  /** False for a کارشناس — the API only ever answers with their own rows, so
   *  the UI drops the controls that could only ever return those anyway. */
  sees_all: boolean;
  /** A non-manager account with no salesperson row behind it. It legitimately
   *  sees nothing, and an empty CRM has to say why rather than look broken. */
  unlinked: boolean;
  /** Which book this account works — "team" | "organizational" | "b2b" — or
   *  null for the CEO and admins, who read every department's. */
  channel: string | null;
  /** That book's name, e.g. «فروش بانکی». Empty when there is no single one. */
  channel_label: string;
}

/** Payload for creating/updating a deal, lines included. */
export interface DealInput {
  customer: number;
  title?: string;
  owner?: number | null;
  stage?: number | null;
  lead_source?: number | null;
  lost_reason?: number | null;
  lost_note?: string;
  discount_rial?: string | number;
  shipping_cost_rial?: string | number;
  other_cost_rial?: string | number;
  expected_close_date?: string | null;
  opened_at?: string;
  items: {
    product: number;
    quantity: string | number;
    unit_price_rial: string | number;
    unit_cost_rial?: string | number;
    discount_pct?: string | number;
  }[];
}


/**
 * A suspected duplicate awaiting a person.
 *
 * Both sides travel together — the CRM row and the accounting row — because
 * the screen's whole job is the comparison, and fetching the second half per
 * card would mean 160 extra requests and a list that fills in piecemeal.
 */
export interface MatchSide {
  id?: number;
  code: string;
  name_fa: string;
  phone: string;
  mobile?: string;
  city: string;
  province: string;
  national_id: string;
  economic_code: string;
  address: string;
  owner?: string;
  status_display?: string;
  deals?: number;
  invoices?: number;
  group?: string;
  rep?: string;
  terms?: string;
}

export interface MatchCandidate {
  id: number;
  source: string;
  external_id: string;
  external_name: string;
  method: string;
  method_display: string;
  score: string;
  state: "pending" | "accepted" | "rejected";
  state_display: string;
  confidence: "definite" | "suspect";
  reason: string;
  decided_at: string | null;
  decided_by_name: string;
  crm: MatchSide;
  arpa: MatchSide;
}

export interface MatchSummary {
  by_method: { key: string; label: string; count: number }[];
  by_state: Record<string, number>;
  by_confidence: Record<string, number>;
  pending: number;
}

/**
 * One آرپا invoice. Read-only in the CRM: it is accounting's record, and an
 * edit made here would be overwritten by — or disagree with — the ledger.
 * `amount_rial` is net of discount and before VAT; returns are negative.
 */
export interface CrmInvoice {
  id: number;
  number: string;
  kind: "sale" | "return";
  kind_display: string;
  issued_at: string;
  issued_jalali: string;
  customer: number;
  customer_name: string;
  owner: number | null;
  owner_name: string;
  deal: number | null;
  deal_title: string;
  amount_rial: string;
  vat_rial: string;
  total_rial: string;
  unsettled_rial: string;
  settled_rial: string;
  /** آرپا's «دسته بندی»: رسمی / عمومی. */
  category?: string;
  payment_terms: string;
}

/** کارتابل امروز — the work that is owed right now, not a windowed report. */
export interface CrmToday {
  as_of: string;
  owner: number | null;
  counters: {
    overdue: number;
    /** Overdue past `thresholds.backlog_days` — counted, not listed. */
    backlog: number;
    due_today: number;
    pending_follow_up: number;
    stale_deals: number;
    no_next_action: number;
    quiet_customers: number;
    activities_today: number;
    open_count: number;
    open_amount: number;
    open_weighted: number;
  };
  overdue: CrmTask[];
  due_today: CrmTask[];
  upcoming: CrmTask[];
  pending_follow_up: CrmActivity[];
  stale_deals: Deal[];
  closing_soon: Deal[];
  no_next_action: Deal[];
  quiet_customers: CrmCustomer[];
  thresholds: { stale_days: number; dormant_days: number; horizon_days: number; backlog_days: number };
}

export interface CrmTask {
  id: number;
  title: string;
  customer: number | null;
  customer_name: string;
  deal: number | null;
  owner: number | null;
  owner_name: string;
  kind: string;
  kind_display: string;
  due_at: string;
  due_jalali: string;
  done_at: string | null;
  is_done: boolean;
  note: string;
}

export interface MergeExcelSide { id: number; code: string; name_fa: string }
export interface MergeExcelResult {
  groups: { mark: string; keep: MergeExcelSide | null; absorb: MergeExcelSide[]; error: string; names?: string[] }[];
  ready: number;
  rows: number;
  merged: number;
  problems: string[];
  committed: boolean;
}

export const crmApi = {
  async options(): Promise<CrmOptions> {
    const { data } = await api.get("/crm/options/");
    return data;
  },

  /** Switch this account between the real customer file and the showroom. */
  async me(): Promise<CrmMe> {
    const { data } = await api.get("/crm/me/");
    return data;
  },

  /** Customers and deals matching `q`, scoped like the lists. */
  async search(q: string): Promise<{ customers: CrmCustomer[]; deals: Deal[] }> {
    const { data } = await api.get("/crm/search/", { params: { q } });
    return data;
  },

  async today(params: Params = {}): Promise<CrmToday> {
    const { data } = await api.get("/crm/today/", { params: clean(params) });
    return data;
  },

  async dashboard(params: Params = {}): Promise<CrmDashboard> {
    const { data } = await api.get("/crm/dashboard/", { params: clean(params) });
    return data;
  },

  async geo(params: Params = {}): Promise<GeoOverview> {
    const { data } = await api.get("/crm/geo/", { params: clean(params) });
    return data;
  },

  async geoProvince(province: number, params: Params = {}): Promise<GeoProvince> {
    const { data } = await api.get("/crm/geo/", { params: clean({ ...params, province }) });
    return data;
  },

  async reportIndex(): Promise<{
    reports: { key: string; title: string; axes: string[]; section?: string }[];
    sections?: string[];
    axis_labels: Record<string, string>;
  }> {
    const { data } = await api.get("/crm/reports/");
    return data;
  },

  async report(key: string, params: Params = {}): Promise<ReportData> {
    const { data } = await api.get(`/crm/reports/${key}/`, { params: clean(params) });
    return data;
  },

  async pipeline(params: Params = {}): Promise<{ columns: PipelineColumn[]; forecast: ForecastBucket[] }> {
    const { data } = await api.get("/crm/pipeline/", { params: clean(params) });
    return data;
  },

  // ---- records ---------------------------------------------------------
  async deals(params: Params = {}) {
    const { data } = await api.get("/crm/deals/", { params: clean(params) });
    return data as { count: number; results: Deal[] };
  },

  async deal(id: number): Promise<Deal> {
    const { data } = await api.get(`/crm/deals/${id}/`);
    return data;
  },

  async dealSummary(params: Params = {}) {
    const { data } = await api.get("/crm/deals/summary/", { params: clean(params) });
    return data as { count: number; amount: number; profit: number | null; cost: number; margin_pct: number | null };
  },

  async dealHistory(id: number) {
    const { data } = await api.get(`/crm/deals/${id}/history/`);
    return data as { id: number; from_name: string; to_name: string; at_jalali: string; days_in_previous: number }[];
  },

  async moveDeal(id: number, stage: number, extra: Params = {}) {
    const { data } = await api.post(`/crm/deals/${id}/move/`, { stage, ...extra });
    return data as Deal;
  },

  async customers(params: Params = {}) {
    const { data } = await api.get("/crm/customers/", { params: clean(params) });
    return data as { count: number; results: CrmCustomer[] };
  },

  async customer(id: number): Promise<CrmCustomer> {
    const { data } = await api.get(`/crm/customers/${id}/`);
    return data;
  },

  async customerTimeline(id: number) {
    const { data } = await api.get(`/crm/customers/${id}/timeline/`);
    return data as { activities: CrmActivity[]; deals: Deal[] };
  },

  async invoices(params: Params = {}) {
    const { data } = await api.get("/crm/invoices/", { params: clean(params) });
    return data as { count: number; results: CrmInvoice[] };
  },

  async activities(params: Params = {}) {
    const { data } = await api.get("/crm/activities/", { params: clean(params) });
    return data as { count: number; results: CrmActivity[] };
  },

  async activitySummary(params: Params = {}) {
    const { data } = await api.get("/crm/activities/summary/", { params: clean(params) });
    return data as { count: number; success: number; success_rate: number; customers: number; minutes: number };
  },

  async feedback(params: Params = {}) {
    const { data } = await api.get("/crm/feedback/", { params: clean(params) });
    return data as { count: number; results: any[] };
  },

  async tasks(params: Params = {}) {
    const { data } = await api.get("/crm/tasks/", { params: clean(params) });
    return data as { count: number; results: any[] };
  },

  async completeTask(id: number) {
    const { data } = await api.post(`/crm/tasks/${id}/complete/`);
    return data;
  },

  // ---- writes ----------------------------------------------------------
  async saveCustomer(payload: Record<string, any>, id?: number) {
    const { data } = id
      ? await api.patch(`/crm/customers/${id}/`, payload)
      : await api.post("/crm/customers/", payload);
    return data as CrmCustomer & { id: number };
  },

  /** One value onto many customers (group, province, status, lead source…) in one request. */
  async bulkUpdateCustomers(ids: number[], fields: Record<string, unknown>): Promise<{ updated: number }> {
    const { data } = await api.post("/crm/customers/bulk-update/", { ids, fields });
    return data;
  },

  // ---- province / zone responsibilities ------------------------------------
  async territories(): Promise<TerritoryRow[]> {
    const { data } = await api.get("/crm/territories/");
    return data;
  },
  async saveTerritory(payload: {
    province: number; zone: number | null; role: string; employee: number; channel?: string;
  }): Promise<TerritoryRow> {
    const { data } = await api.post("/crm/territories/", payload);
    return data;
  },
  async deleteTerritory(id: number) {
    await api.delete(`/crm/territories/${id}/`);
  },

  // ---- customer groups ----------------------------------------------------
  async groups(): Promise<CustomerGroupRow[]> {
    const { data } = await api.get("/crm/groups/", { params: { page_size: 500 } });
    return data.results ?? data;
  },
  async saveGroup(payload: { name_fa: string; color?: string }, id?: number): Promise<CustomerGroupRow> {
    const { data } = id ? await api.patch(`/crm/groups/${id}/`, payload) : await api.post("/crm/groups/", payload);
    return data;
  },
  async moveGroup(id: number, moveTo: number): Promise<{ moved: number }> {
    const { data } = await api.post(`/crm/groups/${id}/move/`, { move_to: moveTo });
    return data;
  },
  /** A group's customers (with their deals) into its owning book; no id = every owned group. */
  async alignGroup(id?: number): Promise<{ moved: number }> {
    const { data } = await api.post(id ? `/crm/groups/${id}/align/` : "/crm/groups/align-all/");
    return data;
  },
  async deleteGroup(id: number, moveTo?: number): Promise<{ moved: number }> {
    const { data } = await api.delete(`/crm/groups/${id}/`, { params: moveTo ? { move_to: moveTo } : {} });
    return data;
  },

  /** Customers that may be this one — a suggestion, never a decision. */
  async similarCustomers(id: number): Promise<SimilarCustomer[]> {
    const { data } = await api.get(`/crm/customers/${id}/similar/`);
    return data;
  },

  /** Fold one customer into another; `keep` says which survives. */
  async mergeCustomer(
    id: number, other: number, keep: "this" | "other",
  ): Promise<{ id: number; absorbed: number; moved: Record<string, number>; last_activity_at: string | null }> {
    const { data } = await api.post(`/crm/customers/${id}/merge/`, { other, keep });
    return data;
  },

  /** سابقه ادغام — merges this customer took part in, with both sides' fields as they were. */
  async customerMerges(id: number): Promise<CustomerMergeRecord[]> {
    const { data } = await api.get(`/crm/customers/${id}/merges/`);
    return data;
  },

  /** تنظیمات تشخیص تکراری. */
  async crmConfig(): Promise<CrmConfig> {
    const { data } = await api.get("/crm/config/");
    return data;
  },
  async saveCrmConfig(payload: Partial<CrmConfig>): Promise<CrmConfig> {
    const { data } = await api.patch("/crm/config/", payload);
    return data;
  },

  /** The whole file against itself; `dry_run` counts without queueing. Never merges. */
  async scanDuplicates(dryRun = false): Promise<{
    found: number; definite: number; suspect: number; queued: number; crowded: number;
  }> {
    const { data } = await api.post("/crm/match-candidates/scan/", { dry_run: dryRun });
    return data;
  },

  /** How many open pairs are definite (`preview`), or merge all of them. */
  async acceptDefinite(preview = false) {
    const url = "/crm/match-candidates/accept-definite/";
    const { data } = preview ? await api.get(url) : await api.post(url);
    return data as {
      definite: number;
      merged: number;
      failed: { name_fa: string; reason: string }[];
    };
  },

  async deleteCustomer(id: number) {
    await api.delete(`/crm/customers/${id}/`);
  },

  async saveDeal(payload: DealInput | Record<string, any>, id?: number) {
    const { data } = id
      ? await api.patch(`/crm/deals/${id}/`, payload)
      : await api.post("/crm/deals/", payload);
    return data as { id: number };
  },

  async deleteDeal(id: number) {
    await api.delete(`/crm/deals/${id}/`);
  },

  async saveActivity(payload: Record<string, any>, id?: number) {
    const { data } = id
      ? await api.patch(`/crm/activities/${id}/`, payload)
      : await api.post("/crm/activities/", payload);
    return data as CrmActivity;
  },

  async deleteActivity(id: number) {
    await api.delete(`/crm/activities/${id}/`);
  },

  async saveTask(payload: Record<string, any>, id?: number) {
    const { data } = id
      ? await api.patch(`/crm/tasks/${id}/`, payload)
      : await api.post("/crm/tasks/", payload);
    return data;
  },

  async deleteTask(id: number) {
    await api.delete(`/crm/tasks/${id}/`);
  },

  /** Fetch the records behind an aggregate row. */
  /**
   * گزارش → اکسل. The server builds the workbook: a browser-side CSV could
   * only ever hold what the screen had already fetched.
   */
  async exportReport(key: string, params: Params = {}) {
    return api.get(`/crm/reports/${key}/export/`, {
      params: clean(params), responseType: "blob",
    });
  },

  /**
   * ریز رکوردها → اکسل, every matching record rather than the page on screen.
   * It replays the same `drill` payload the drawer lists from, so the file
   * and the drawer answer the same question.
   */
  /** Any CRM endpoint that answers a workbook (dashboard, map, کنترل داده…). */
  async exportUrl(url: string, params: Params = {}) {
    return api.get(url, { params: clean(params), responseType: "blob" });
  },

  async exportDrill(d: Drill, title: string, extra: Params = {}) {
    return api.get("/crm/export/drill/", {
      // Not `kind`: an activities drill carries its own `kind` (call, meeting…)
      // and the export's record type used to overwrite it — every activities
      // export came back empty.
      params: clean({ ...d.params, export_kind: d.kind ?? "deals", title, ...extra }),
      responseType: "blob",
    });
  },

  async drill(d: Drill, extra: Params = {}) {
    const params = clean({ ...d.params, ...extra });
    switch (d.kind) {
      case "customers":
        return { kind: d.kind, ...(await this.customers(params)) };
      case "activities":
        return { kind: d.kind, ...(await this.activities(params)) };
      case "feedback":
        return { kind: d.kind, ...(await this.feedback(params)) };
      case "invoices":
        return { kind: d.kind, ...(await this.invoices(params)) };
      default:
        return { kind: "deals", ...(await this.deals(params)) };
    }
  },

  /**
   * Send customers to the merge queue.
   *
   * Two selected rows are queued as a pair; any other count makes the matcher
   * hunt for each one's twin. Never merges — the whole point of the queue is
   * that fusing two customers' histories is invisible once done.
   */
  /** Several deals to one stage — each still gets its own stage event. */
  async bulkMoveDeals(ids: number[], stage: number, extra: Params = {}) {
    const { data } = await api.post("/crm/deals/bulk-move/", { ids, stage, ...extra });
    return data as { moved: number };
  },

  /** Hand the selected rows to another کارشناس (managers only). */
  async bulkAssign(kind: "deals" | "customers", ids: number[], owner: number) {
    const { data } = await api.post(`/crm/${kind}/bulk-assign/`, { ids, owner });
    return data as { updated: number; owner_name: string };
  },

  async bulkReview(ids: number[]) {
    const { data } = await api.post("/crm/customers/bulk-review/", { ids });
    return data as {
      queued: number;
      pairs: { primary: string; duplicate: string; method: string }[];
      skipped: { name_fa: string; reason: string }[];
    };
  },

  /** Delete customers that carry no history; the rest come back with a reason. */
  async bulkDelete(ids: number[]) {
    const { data } = await api.post("/crm/customers/bulk-delete/", { ids });
    return data as {
      deleted: number;
      blocked: { id: number; name_fa: string; reason: string }[];
    };
  },

  // ---- ورود مشتریان از تیم‌یار ----------------------------------------------
  async teamyarImport(files: File[], commit: boolean): Promise<TeamyarImportResult> {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("commit", commit ? "1" : "0");
    const { data } = await api.post("/crm/teamyar-import/", fd, { timeout: 0 });
    return data;
  },

  /** The customers export with «ادغام» marked, sent back. `commit` off = preview only. */
  async mergeExcel(file: File, commit: boolean): Promise<MergeExcelResult> {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("commit", commit ? "1" : "0");
    const { data } = await api.post("/crm/customers/merge-excel/", fd, { timeout: 0 });
    return data;
  },

  async teamyarImports(): Promise<{ imports: DidarImportRow[] }> {
    const { data } = await api.get("/crm/teamyar-import/");
    return data;
  },

  // ---- کنترل داده ------------------------------------------------------------
  async checks(): Promise<{ checks: DataCheck[]; at: string }> {
    const { data } = await api.get("/crm/checks/");
    return data;
  },

  // ---- پاک‌سازی داده --------------------------------------------------------
  async wipeInfo(): Promise<WipeInfo> {
    const { data } = await api.get("/crm/wipe/");
    return data;
  },

  async wipe(confirm: string): Promise<WipeInfo & { removed: Record<string, number> }> {
    const { data } = await api.post("/crm/wipe/", { confirm });
    return data;
  },

  // ---- ورود از دیدار -----------------------------------------------------
  /** Preview (rolled back) or import any number of دیدار exports at once. */
  async didarImport(files: File[], commit: boolean): Promise<DidarImportResult> {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("commit", commit ? "1" : "0");
    const { data } = await api.post("/crm/didar-import/", fd, { timeout: 0 });
    return data;
  },

  async didarImports(): Promise<{ imports: DidarImportRow[] }> {
    const { data } = await api.get("/crm/didar-import/");
    return data;
  },

  // ---- ورود از آرپا ------------------------------------------------------
  /** Preview (commit=false: run and roll back) or import one آرپا export. */
  async arpaImport(file: File, book: ArpaBook, commit: boolean): Promise<ArpaImportResult> {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("book", book);
    fd.append("commit", commit ? "1" : "0");
    const { data } = await api.post("/crm/arpa-import/", fd);
    return data;
  },

  /** «بازگشت»: undo one upload — the invoices go back to how they were before it. */
  async arpaImportRevert(id: number): Promise<{ removed: number; restored: number }> {
    const { data } = await api.post(`/crm/arpa-import/${id}/revert/`);
    return data;
  },

  async arpaImports(): Promise<{ imports: ArpaImportRow[]; pending_suspect: number }> {
    const { data } = await api.get("/crm/arpa-import/");
    return data;
  },

  async suspectInvoices(params: Params = {}): Promise<SuspectList> {
    const { data } = await api.get("/crm/suspect-invoices/", { params: clean(params) });
    return data;
  },

  async decideSuspect(ids: number[], decision: SuspectState, channel = ""): Promise<{ updated: number }> {
    const { data } = await api.post("/crm/suspect-invoices/", { ids, decision, channel });
    return data;
  },

  // ---- merge review ------------------------------------------------------
  async matchCandidates(params: Params = {}) {
    const { data } = await api.get("/crm/match-candidates/", { params: clean(params) });
    return data as { count: number; results: MatchCandidate[] };
  },

  async matchSummary(): Promise<MatchSummary> {
    const { data } = await api.get("/crm/match-candidates/summary/");
    return data;
  },

  /** Customers sharing the party's name — the choice the «ambig» tier needs. */
  async matchAlternatives(id: number) {
    const { data } = await api.get(`/crm/match-candidates/${id}/alternatives/`);
    return data as MatchSide[];
  },

  /** «Same customer.» `customer` overrides the suggested target. */
  async acceptMatch(id: number, customer?: number) {
    const { data } = await api.post(`/crm/match-candidates/${id}/accept/`, { customer });
    return data as { state: string; customer: { id: number; name_fa: string } };
  },

  /** «Different customers» — which creates the account, rather than dropping it. */
  async rejectMatch(id: number) {
    const { data } = await api.post(`/crm/match-candidates/${id}/reject/`);
    return data as { state: string; created: { id: number; name_fa: string } };
  },
};

// ---- ورود از آرپا -----------------------------------------------------------
export type ArpaBook = "main" | "rollmarket";
export type SuspectState = "suspect" | "real" | "fake";

export interface ArpaImportResult {
  rows: number;
  created: number;
  updated: number;
  unchanged: number;
  skipped: { number: string; reason: string }[];
  suspect: number;
  suspect_amount: number;
  customers_created: number;
  /** New customers that looked like an existing one, sent to بازبینی تطبیق. */
  queued_for_review?: number;
  amount: number;
  by_channel: Record<string, number>;
  by_kind: Record<string, { count: number; amount: number }>;
  unknown_reps: { name: string; count: number }[];
  date_from: string | null;
  date_to: string | null;
  columns: number;
  /** Every row was already in, unchanged — the file was imported before. */
  nothing_new: boolean;
  committed: boolean;
  book: ArpaBook;
  file_name: string;
  previous: { at: string; by: string } | null;
}

export interface ArpaImportRow {
  id: number;
  file_name: string;
  book: ArpaBook;
  book_display: string;
  at: string;
  by: string;
  rows: number;
  created: number;
  updated: number;
  unchanged: number;
  skipped: number;
  suspect: number;
  customers_created: number;
  /** New customers that looked like an existing one, sent to بازبینی تطبیق. */
  queued_for_review?: number;
  amount: number;
  date_from: string;
  date_to: string;
  /** The book's newest upload still in force, with what undoing it needs. */
  can_revert: boolean;
  reverted_at: string | null;
  reverted_by: string;
}

export interface SuspectInvoice {
  id: number;
  number: string;
  kind: string;
  book: ArpaBook;
  book_display: string;
  issued_jalali: string;
  customer_id: number | null;
  customer: string;
  amount: number;
  owner: string;
  created_by: string;
  responsible: string;
  payment_terms: string;
  channel: string;
  reviewed_by: string;
  reviewed_at: string | null;
}

export interface SuspectList {
  state: SuspectState;
  rows: SuspectInvoice[];
  counts: Partial<Record<SuspectState, { count: number; amount: number }>>;
}

// ---- ورود از دیدار ---------------------------------------------------------
export interface DidarKindResult {
  label: string;
  rows: number;
  created: number;
  updated: number;
  unchanged: number;
  merged: number;
  skipped: Record<string, number>;
}

export interface DidarImportResult {
  files: { file: string; sheets: { kind: string; label: string; rows: number }[] }[];
  kinds: Record<string, DidarKindResult>;
  created: number;
  updated: number;
  customers_created: number;
  /** New customers that looked like an existing one, sent to بازبینی تطبیق. */
  queued_for_review?: number;
  unknown_reps: { name: string; count: number }[];
  nothing_new: boolean;
  committed: boolean;
  previous: { at: string; by: string } | null;
}

export interface DidarImportRow {
  id: number;
  file_name: string;
  at: string;
  by: string;
  rows: number;
  created: number;
  updated: number;
  unchanged: number;
  skipped: number;
  customers_created: number;
  /** New customers that looked like an existing one, sent to بازبینی تطبیق. */
  queued_for_review?: number;
}

// ---- پاک‌سازی داده -----------------------------------------------------------
export interface WipeInfo {
  remove: { key: string; label: string; count: number }[];
  keep: { customers: number };
  confirm: string;
}

// ---- ورود مشتریان / کنترل داده ----------------------------------------------
export interface TeamyarImportResult {
  files: { file: string; sheets: { sheet: string; rows: number }[] }[];
  rows: number;
  created: number;
  updated: number;
  unchanged: number;
  duplicate: number;
  queued_for_review?: number;
  matched_by: Record<string, number>;
  skipped: Record<string, number>;
  unknown_reps: { name: string; count: number }[];
  nothing_new: boolean;
  committed: boolean;
  previous: { at: string; by: string } | null;
}

export interface DataCheckRow {
  kind: "deal" | "customer" | "invoice" | "suspect" | "group";
  id: number;
  title: string;
  customer: string;
  customer_id: number | null;
  detail: string;
  ids?: number[];
}

export interface DataCheck {
  key: string;
  label: string;
  why: string;
  severity: "high" | "medium" | "low";
  count: number;
  rows: DataCheckRow[];
}

export interface SimilarCustomer {
  id: number;
  name_fa: string;
  city: string;
  province: string;
  owner: string;
  phone: string;
  national_id: string;
  deals: number;
  invoices: number;
  why: string[];
}
