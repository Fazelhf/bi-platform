/**
 * فروش ۲ API — پیش‌فاکتور، فاکتور، مرجوعی، حواله، دریافت و چک.
 *
 * Money comes back as strings so a Rial figure never rounds through a float
 * on its way to the screen.
 */
import api from "./client";

export type DocKind = "proforma" | "invoice" | "return";
export type DocStatus = "draft" | "issued" | "cancelled";
/** How far a proforma has been invoiced — counted from its invoices, never stored. */
export type InvoicingState = "open" | "partial" | "full" | "closed";
export type ReturnType = "goods" | "undelivered";

export interface CheckItem {
  code: string;
  level: "error" | "block" | "warn";
  message: string;
  line: number | null;
}

export interface DocLine {
  id?: number;
  source_line: number | null;
  product: number;
  product_code?: string;
  product_name: string;
  unit: string;
  /** 48 or 55 gsm for a roll; null for anything else. */
  grammage: number | null;
  description: string;
  quantity: string;
  unit_price_rial: string;
  discount_pct: string;
  gross_rial?: string;
  discount_rial?: string;
  net_rial?: string;
  vat_rial?: string;
  total_rial?: string;
  unit_cost_rial?: string;
  min_price_rial?: string;
  /** Issued proforma lines. */
  invoiced_qty?: string;
  remaining_qty?: string;
  /** Issued invoice lines (spec §2): D, R, X and what they allow. */
  delivered_qty?: string;
  returned_qty?: string;
  reduced_qty?: string;
  deliverable_qty?: string;
  returnable_qty?: string;
}

export interface DocSummary {
  id: number;
  kind: DocKind;
  kind_label: string;
  number: string;
  status: DocStatus;
  status_label: string;
  customer: number;
  display_customer: string;
  salesperson: number | null;
  salesperson_name: string;
  source: number | null;
  source_number: string;
  doc_date: string;
  valid_until: string | null;
  due_date: string | null;
  settlement: string;
  settlement_label: string;
  is_official: boolean;
  net_rial: string;
  vat_rial: string;
  total_rial: string;
  cost_rial: string;
  profit_rial: string;
  override_reason: string;
  is_expired: boolean;
}

export interface SalesDoc extends DocSummary {
  lines: DocLine[];
  channel: string;
  deal: number | null;
  warehouse: number | null;
  warehouse_name: string;
  vat_pct: string;
  subtotal_rial: string;
  discount_rial: string;
  note: string;
  issue_checks: CheckItem[];
  issued_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string;
  customer_name: string;
  customer_national_id: string;
  customer_economic_code: string;
  customer_address: string;
  customer_postal_code: string;
  customer_phone: string;
  derived: { id: number; kind: DocKind; kind_label: string; number: string; status: DocStatus; status_label: string }[];
  settlement_state: { allocated_rial: string; returned_rial: string; remaining_rial: string; is_settled: boolean } | null;
  delivery_state: "none" | "partial" | "full" | null;
  invoicing_state: InvoicingState | null;
  return_type: ReturnType;
  closed_at: string | null;
  close_reason: string;
  customer_info: {
    id: number; name_fa: string; national_id: string; economic_code: string;
    address: string; postal_code: string; phone: string;
  };
}

export interface Balance {
  invoiced_rial: string;
  returned_rial: string;
  paid_rial: string;
  balance_rial: string;
  cheques_pending_rial: string;
  exposure_rial: string;
  credit_limit_rial: string | null;
  available_rial: string | null;
  on_hold: boolean;
  /** The balance is مطالبات's (آرپا ledger), not this system's documents. */
  from_ledger?: boolean;
}

export interface CustomerRow {
  id: number;
  code: string;
  name_fa: string;
  national_id: string;
  economic_code: string;
  phone: string;
  city: string;
  province: string;
  owner: number | null;
  owner_name: string;
  address: string;
  postal_code: string;
  payment_terms: string;
  balance?: Balance;
}

export interface CustomerAccount {
  credit_limit_rial: string | null;
  credit_days: number;
  on_hold: boolean;
  note: string;
}

export interface CustomerDetail extends CustomerRow {
  balance: Balance;
  account: CustomerAccount;
  vat_cert_expires_at: string | null;
  documents: DocSummary[];
  receipts: Receipt[];
  open_invoices: { id: number; number: string; doc_date: string; due_date: string | null; total_rial: string; remaining_rial: string }[];
}

/** A price cell: the 200-roll list price, رسمی and غیر رسمی, for one grammage ("48" | "55" | "0"). */
export interface PriceCell { official: string | null; unofficial: string | null }

/** A price cell: the 200-roll list price, رسمی and غیر رسمی, for one grammage ("48" | "55" | "0"). */
export interface PriceCell { official: string | null; unofficial: string | null }

export interface ProductRow {
  id: number;
  code: string;
  name_fa: string;
  category: string;
  unit_label: string;
  is_sellable: boolean;
  min_price_rial: string;
  width_mm: number | null;
  length_m: number | null;
  is_printed: boolean;
  is_roll: boolean;
  prices: Record<string, PriceCell>;
  /** `since`: the day (YYYYMMDD) the cost in force started — costs may change mid-month. */
  costs: Record<string, { cost_rial: string | null; month: number | null; since?: number | null }>;
}

export interface DeliveryLine {
  id?: number;
  invoice_line: number;
  product_name?: string;
  unit?: string;
  invoiced_qty?: string;
  quantity: string;
}

export interface Delivery {
  id: number;
  number: string;
  status: "draft" | "issued" | "cancelled";
  status_label: string;
  invoice: number;
  invoice_number: string;
  customer_name: string;
  warehouse: number | null;
  warehouse_name: string;
  delivery_date: string;
  receiver_name: string;
  driver_name: string;
  driver_phone: string;
  vehicle_plate: string;
  waybill_no: string;
  shipping_address: string;
  note: string;
  issued_at: string | null;
  cancel_reason: string;
  lines: DeliveryLine[];
}

export interface Receipt {
  id: number;
  number: string;
  status: "issued" | "cancelled";
  status_label: string;
  customer: number;
  customer_name: string;
  received_on: string;
  method: "cash" | "transfer" | "pos" | "cheque";
  method_label: string;
  amount_rial: string;
  bank_account: number | null;
  bank_account_label: string;
  reference_no: string;
  cheque_no: string;
  sayad_no: string;
  cheque_bank: string;
  cheque_due_date: string | null;
  cheque_drawer: string;
  cheque_status: string;
  cheque_status_label: string;
  /** Finance confirms the money arrived; until then the receipt pays nothing. */
  finance_status: "pending" | "confirmed" | "rejected";
  finance_status_label: string;
  finance_note: string;
  finance_at: string | null;
  /** ثبت در سامانه صیاد. */
  sayad_registered: boolean;
  sayad_registered_at: string | null;
  /** When an unregistered cheque stops counting; null once registered. */
  sayad_deadline: string | null;
  /** Unregistered past its 48 hours: it no longer counts as paid. */
  is_lapsed: boolean;
  note: string;
  cancel_reason: string;
  allocations: { id: number; invoice: number; invoice_number: string; invoice_total_rial: string; amount_rial: string }[];
  unallocated_rial: string;
  counts_as_paid: boolean;
}

export interface Options {
  settings: { vat_pct: string; proforma_valid_days: number; default_warehouse: number | null; credit_policy: string };
  warehouses: Warehouse[];
  salespeople: { id: number; name: string }[];
  bank_accounts: { id: number; label: string; kind: string }[];
  channels: { value: string; label: string }[];
  settlements: { value: string; label: string }[];
  receipt_methods: { value: string; label: string }[];
  cheque_statuses: { value: string; label: string }[];
}

export interface Warehouse {
  id: number;
  code: string;
  name_fa: string;
  address: string;
  is_active: boolean;
}

export interface Settings {
  company_name: string;
  economic_code: string;
  national_id: string;
  registration_no: string;
  address: string;
  postal_code: string;
  phone: string;
  vat_pct: string;
  proforma_valid_days: number;
  credit_policy: "block" | "warn" | "off";
  print_terms: string;
  default_warehouse: number | null;
  margin_floor_pct: string;
  big_order_factor: string;
  grade_weights: Record<GradePart, number>;
}

export type Grade = "SP" | "A" | "B" | "C";
export type GradePart = "profit" | "collection" | "volume" | "strategic" | "service" | "growth";

export interface GradeRow {
  customer: number;
  name: string;
  code: string;
  owner_name: string;
  score: number;
  suggested: Grade;
  parts: Record<GradePart, number>;
  facts: Record<GradePart, string>;
  grade: Grade | "";
  strategic_score: number;
  grade_score: string | null;
  grade_note: string;
  grade_set_at: string | null;
  grade_set_by: string;
}

export interface KpiMonth {
  jalali_year: number;
  jalali_month: number;
  net_rial: string;
  margin_pct: number | null;
  active_customers: number;
  new_customers: number;
  profitable_customers: number;
  proformas: number;
  converted: number;
  conversion_pct: number | null;
  avg_conversion_days: number | null;
  due_rial: string;
  on_time_rial: string;
  on_time_pct: number | null;
  repeat_pct: number | null;
}

export interface Summary {
  month: { jalali_year: number; jalali_month: number };
  month_invoiced_rial: string;
  month_invoice_count: number;
  month_profit_rial: string;
  month_returns_rial: string;
  month_received_rial: string;
  receivable_rial: string;
  overdue_rial: string;
  /** Debtors in مطالبات not linked to a CRM customer. */
  receivable_unlinked?: { count: number; rial: string };
  cheques_pending_rial: string;
  cheques_due_week: Receipt[];
  open_proformas: number;
  drafts: number;
  loss_overrides: number;
  undelivered_invoices: number;
  top_customers: { customer: number; name: string; net_rial: string }[];
}

export interface SalesListRow {
  doc_id: number;
  kind: DocKind;
  kind_label: string;
  number: string;
  doc_date: string;
  customer: string;
  salesperson: string;
  product: string;
  unit: string;
  quantity: string;
  unit_price_rial: string;
  discount_rial: string;
  net_rial: string;
  vat_rial: string;
  total_rial: string;
  cost_rial: string;
  profit_rial: string;
}

export interface ReceivableRow {
  customer: number;
  name: string;
  due_rial: string;
  cash_rial: string;
  cheque_registered_rial: string;
  cheque_unregistered_rial: string;
  pending_finance_rial: string;
  unpaid_rial: string;
  unregistered_deadline: string | null;
}

/** پاک‌سازی مطالبات (پنل مدیریت) — see apps/sales2/wipe.py. */
export interface ReceivablesWipeInfo {
  parts: { key: string; label: string; default: boolean; reload: string; items: { label: string; count: number }[] }[];
  confirm: string;
}

/** منشأ مطالبات — the total taken apart (see services.receivables_sources). */
export interface ReceivableSources {
  lines: { key: string; sign: 1 | -1; label: string; origin: string; count: number; amount: string; note: string }[];
  due: string;
  unpaid: string;
  by_month: { year: number; month: number; count: number; unsettled_count: number; invoiced: string; settled: string }[];
  compare: { key: string; label: string; amount: string; note: string }[];
  counts: { customers_invoiced: number; customers_without_any_payment: number };
}

export interface CustomerReceivableSources {
  items: {
    kind: "opening" | "invoice" | "return"; label: string; date: string | null; number: string;
    arpa_no: string; origin: string; doc?: number; amount: string; settled: string; remaining: string;
  }[];
  receipts: {
    number: string; date: string | null; method: string; origin: string; amount: string;
    counts: boolean; status: string; note: string;
  }[];
  unallocated: string;
}

export interface PriceSheetRow {
  id?: number;
  width_mm: number;
  length_m: number;
  cut_fee_rial: string;
  print_fee_rial: string;
  waste_pct: string | null;
  note: string;
}

export interface QtyTier { min_qty: number; pct: number }

/** A month's price lists: «لیست ۱ از ۱ شهریور، لیست ۲ از ۶ شهریور». */
export interface PriceMonth {
  jalali_year: number;
  jalali_month: number;
  /** The version shown; null when the month has none of its own. */
  day: number | null;
  versions: { day: number; n: number }[];
  sheets: PriceSheet[];
}

export interface PriceSheet {
  id: number;
  name: string;
  grammage: 48 | 55;
  grammage_label: string;
  is_official: boolean;
  base_fi_rial: string;
  waste_pct: string;
  qty_tiers: QtyTier[];
  jalali_year: number;
  jalali_month: number;
  /** The day this version starts on — a month may carry several lists. */
  jalali_day: number;
  /** False: carried from an earlier version; start a version to edit it. */
  is_own_month?: boolean;
  rows: PriceSheetRow[];
  prices: Record<number, Record<string, string>>;
}

export interface Quote {
  price_rial: string | null;
  cost_rial: string | null;
  source: string;
  is_roll: boolean;
  last_sale: { unit_price_rial: string; discount_pct: string; doc_date: string; number: string } | null;
}

export interface CostRow {
  product: number;
  name: string;
  is_roll: boolean;
  /** Per grammage ("48" | "55" | "0"): the cost in force and the month (YYYYMM) it was set in. */
  costs: Record<string, { cost_rial: string | null; month: number | null; source: string }>;
}

export interface CostImportRow {
  product: number;
  name: string;
  grammage: number;
  previous_rial: string | null;
  previous_month: number | null;
  cost_rial: string | null;
  status: "changed" | "new" | "kept" | "same";
  where: string;
}

export interface CostImportResult {
  jalali_year: number;
  jalali_month: number;
  rows: CostImportRow[];
  counts: Record<"changed" | "new" | "kept" | "same", number>;
  unknown: { name: string; where: string }[];
  written?: number;
  products_created?: number;
}

export interface CommissionLine {
  line: number;
  doc_id: number;
  kind: DocKind;
  number: string;
  doc_date: string;
  salesperson_id: number | null;
  salesperson: string;
  customer_id: number;
  customer: string;
  product: string;
  grammage: number | null;
  quantity: string;
  unit_price_rial: string;
  net_rial: string;
  total_rial: string;
  cost_unit_rial: string;
  cost_rial: string;
  margin_pct: string | null;
  rate_pct: string;
  rate_source: "tier" | "override" | "no_cost";
  override_reason: string;
  paid_share_pct: string;
  commission_paid_rial: string;
  commission_net_rial: string;
  commission_pending_rial: string;
}

export interface CommissionPerson {
  salesperson_id: number | null;
  salesperson: string;
  sales_rial: string;
  invoice_count: number;
  active_customers: number;
  new_customers: number;
  profit_rial: string;
  target_rial: string | null;
  target_pct: string | null;
  commission_paid_rial: string;
  commission_net_rial: string;
  commission_pending_rial: string;
  no_cost_lines: number;
  override_lines: number;
}

export interface CommissionFillRow {
  sheet: string; row: number; product: string; pre_date: string;
  grammage: number | null; official: boolean;
  status: "filled" | "warn" | "empty";
  price_200_rial: string | null; final_rial: string | null; list: string; note: string;
}

export interface CommissionFillResult {
  summary: { filled: number; warn: number; empty: number };
  rows: CommissionFillRow[];
  filename: string;
  file_b64: string;
}

export interface CommissionTier { min_margin_pct: string; rate_pct: string }

export interface CommissionSheet {
  jalali_year: number;
  jalali_month: number;
  status: "open" | "approved";
  approved_at: string | null;
  approved_by: string;
  rows: CommissionLine[];
  people: CommissionPerson[];
  tiers: CommissionTier[];
}

export interface StatementEntry {
  date: string;
  type: string;
  label: string;
  ref_id: number;
  debit: string;
  credit: string;
  balance: string;
}

// ---- مطالبات طبق دفتر آرپا ------------------------------------------------
export type LedgerBook = "main" | "second";
export type LedgerBookFilter = LedgerBook | "all";

export interface LedgerColumn { key: string; label: string; year: number | null; month: number | null }
export interface LedgerIssue { level: "error" | "warn" | "info"; message: string; book?: LedgerBook; row?: number | null }

export interface LedgerRow {
  /** The account (one book); for «all», the first of the customer's accounts. */
  id: number;
  /** The CRM customer, when the آرپا party is one. */
  customer: number | null;
  /** That customer's name in CRM, and whether it looks like someone else. */
  customer_name?: string;
  link_doubt?: boolean;
  /** کد حساب of the party's accounts (دفتر اصلی: 12/008/001 and/or 12/008/002). */
  account_codes: string[];
  ignored: boolean;
  ignored_note: string;
  /** On the ignore list: the amount set aside (what the row leaves out, or, in that list, what it shows). */
  set_aside: string | null;
  set_aside_at: string | null;
  /** آرپا's whole balance, before anything was set aside. */
  prior_balance: string;
  name: string;
  book: LedgerBookFilter;
  code: string;
  codes: Partial<Record<LedgerBook, string>>;
  accounts: number[];
  buckets: Record<string, string>;
  by_book: Partial<Record<LedgerBook, string>>;
  prepayment: string;
  balance: string;
  file_balance: string | null;
  /** Finance's corrections on top of آرپا (signed: + owes more), and each one. */
  adjustment: string;
  adjustments: { id: number; account: number; date: string; amount: string; reason: string }[];
  manual_balance: string | null;
  manual_as_of: string | null;
  oldest_open: string | null;
  last_date: string | null;
  note: string;
  marketer: string;
  entries: number;
  open_items: number;
  issues: LedgerIssue[];
  reconciled: boolean;
  has_ledger: boolean;
}

export interface LedgerReport {
  as_of: string;
  book: LedgerBookFilter;
  columns: LedgerColumn[];
  rows: LedgerRow[];
  totals: { buckets: Record<string, string>; prepayment: string; balance: string; manual_balance: string;
    by_book: Record<LedgerBook, string> };
  counts: { accounts: number; with_ledger: number; unreconciled: number; not_in_finance: number };
  /** Parties on the ignore list in this view: how many, and their balance. */
  ignored: { count: number; balance: string };
  /** Date of finance's «گزارش وصولی» last brought in, if any. */
  finance_as_of: string | null;
  /** Per book: the آرپا file in use, when it came in and the last date it runs to. */
  sources: { book: LedgerBook; label: string; file: string; imported_at: string | null;
    last_date: string | null; accounts: number }[];
  /** May this user import, ignore, delete and undo (finance and the system admin)? */
  can_manage: boolean;
  books: { key: LedgerBook; label: string }[];
}

export interface LedgerChange {
  id: number;
  kind: "book_import" | "collections" | "ignore" | "restore" | "delete" | "edit" | "adjust";
  kind_label: string; book: LedgerBook | ""; book_label: string; summary: string;
  created_at: string; user: string; undone_at: string | null; undone_by: string;
  undo_until: string; undoable: boolean;
  /** A later change of the same kind that has to be undone first. */
  blocked_by: number | null;
}

export interface LedgerBookParsed {
  rows: number; parties: number; first_date: string | null; last_date: string | null;
  debit: string; credit: string; file_balance: string | null; computed_balance: string;
  reconciled: boolean; first_bad_row: number | null;
  accounts: { code: string; name: string; parties: number; balance: string }[];
}

export interface LedgerBookImportResult {
  file: string; book: LedgerBook; parsed: LedgerBookParsed; replaces?: number;
  accounts?: number; created?: number; emptied?: number; replaced_old?: number; linked?: number;
}

export interface LedgerParsed {
  rows: number; sheet: string; first_date: string | null; last_date: string | null;
  opening: string; debit: string; credit: string; file_balance: string | null;
  invoices: number; receipts: number; returns: number; other: number;
}

export interface LedgerPayment { date: string; doc_no: string; amount: string; method: string; how: "named" | "fifo" | "opening" }

export interface LedgerItem {
  key: string; kind: "invoice" | "opening" | "other" | "adjust"; number: string; label: string; date: string; doc_no: string;
  amount: string; paid: string; returned: string; remaining: string; settled_on: string | null;
  days_open: number | null; days_to_settle: number | null; due_date: string | null; overdue_days: number | null;
  arpa_total: string | null; salesperson: string; description: string; payments: LedgerPayment[];
}

export interface LedgerCredit {
  date: string; doc_no: string; fixed_no: string; kind: string; method: string; amount: string; invoice_no: string;
  cheque_count: number; left: string; description: string;
  allocations: { label: string; amount: string; how: string }[];
}

/** Finance's correction to a balance: signed (+ owes more, − owes less), with why. */
export interface LedgerAdjustment {
  id: number; account: number; date: string; amount: string; reason: string; by: string;
  created_at: string; updated_at: string;
}

export interface LedgerDetail {
  account: {
    id: number; book: LedgerBook; book_label: string; customer: number | null; name: string; party_code: string;
    customer_name?: string; link_doubt?: boolean; suggestions?: { id: number; name: string }[];
    party_name: string; account_code: string; ignored: boolean; ignored_note: string;
    note: string; marketer: string; source_file: string; imported_at: string | null;
    first_date: string | null; last_date: string | null; opening: string;
    manual_balance: string | null; manual_as_of: string | null;
  };
  as_of: string; balance: string; file_balance: string | null; prepayment: string; reconciled: boolean;
  /** آرپا's balance alone; finance's corrections; balance is the two together. */
  arpa_balance: string; adjustment: string; adjustments: LedgerAdjustment[];
  oldest_open: string | null; issues: LedgerIssue[]; items: LedgerItem[]; credits: LedgerCredit[];
  rows: { row: number; doc_no: string; fixed_no: string; date: string; debit: string; credit: string; balance: string;
    file_balance: string | null; kind: string; invoice_no: string; ticked: boolean; description: string }[];
}

type Params = Record<string, string | number | boolean | undefined | null>;

function clean(p: Params = {}): Params {
  return Object.fromEntries(Object.entries(p).filter(([, v]) => v !== "" && v !== undefined && v !== null));
}

/** DRF pages everything; the screens here want the plain list. */
function rows<T>(data: T[] | { results: T[] }): T[] {
  return Array.isArray(data) ? data : data.results;
}

// ---- داشبورد کانال‌ها (analytics) -------------------------------------------
export type DashChannel = "all" | "team" | "b2b" | "organizational";
export interface DashKpis {
  net_rial: number; gross_rial: number; returns_rial: number; invoices: number;
  avg_invoice_rial: number; active_customers: number; new_customers: number;
  repeat_customers: number; collected_rial: number; collection_pct: number | null;
  receivable_rial: number; profit_rial: number | null; margin_pct: number | null;
  cost_coverage_pct: number; target_rial: number; target_pct: number | null;
  calls: number; call_success_pct: number | null; proformas: number;
}
export interface DashRep {
  id: number | null; name: string; net_rial: number; prev_net_rial: number;
  share_pct: number | null; invoices: number; avg_invoice_rial: number;
  rolls: number; roll_price_rial: number | null;
  active_customers: number; new_customers: number; profit_rial: number | null;
  margin_pct: number | null; target_rial: number; target_pct: number | null;
  collected_rial: number; receivable_rial: number; collection_pct: number | null;
  calls: number; call_success_pct: number | null;
}
export interface DashTrend {
  jy: number; jm: number; label: string; team: number; b2b: number; organizational: number;
  net_rial: number; invoices: number; active_customers: number; new_customers: number;
  target_rial: number;
}
export interface DashData {
  range: { from: [number, number]; to: [number, number]; label: string; start: string; end: string };
  previous: { label: string };
  channel: DashChannel;
  kpis: DashKpis;
  kpis_prev: DashKpis;
  rolls: { quantity: number; avg_price_rial: number | null };
  reps: DashRep[];
  provinces: { id: number | null; name: string; net_rial: number; target_rial: number;
               invoices: number; customers: number; share_pct: number | null }[];
  top_customers: { id: number; name: string; net_rial: number; invoices: number; share_pct: number | null }[];
  pareto: { rows: { id: number; name: string; net_rial: number; cum_pct: number }[];
            customers_for_80: number | null; customers: number };
  products: { category: string; name: string; unit: string; net_rial: number; quantity: number; invoices: number; customers: number }[];
  daily: { date: string; jy: number; jm: number; jd: number; weekday: number; net_rial: number; invoices: number }[];
  weekday: { net_rial: number; invoices: number }[];
  trend: DashTrend[];
  target_total_rial: number;
  channels?: { key: Exclude<DashChannel, "all">; label: string; net_rial: number; invoices: number; share_pct: number | null }[];
  recent_invoices?: { id: number; number: string; date: string; customer: string; net_rial: number }[];
  months: { jy: number; jm: number; label: string }[];
}
export interface DashInvoiceList {
  count: number; net_rial: number;
  rows: { id: number; number: string; date: string; customer_id: number; customer: string;
          rep_id: number | null; rep: string; province: string; channel: string; net_rial: number }[];
}
export interface DashDetail {
  metric: string; title: string;
  summary: { label: string; value: number | null; kind: "money" | "num" | "pct" }[];
  tables: { title: string; columns: { key: string; label: string; kind: string }[]; rows: Record<string, any>[] }[];
}
export interface DashParams {
  channel: DashChannel; from?: string; to?: string; rep?: number | null; province?: number | null;
}

const B = "/sales2";

export const sales2Api = {
  options: () => api.get<Options>(`${B}/options/`).then((r) => r.data),
  /** A page's rows as a workbook: `what` names the page, `p` is what it asked for. */
  exportFile: (what: string, p: Params = {}) =>
    api.get<Blob>(`${B}/export/${what}/`, { params: clean(p), responseType: "blob" }),
  summary: () => api.get<Summary>(`${B}/summary/`).then((r) => r.data),
  analytics: (p: DashParams) =>
    api.get<DashData>(`${B}/analytics/`, {
      params: Object.fromEntries(Object.entries(p).filter(([, v]) => v != null && v !== "")),
    }).then((r) => r.data),
  analyticsDetail: (p: DashParams & { metric: string }) =>
    api.get<DashDetail>(`${B}/analytics/detail/`, {
      params: Object.fromEntries(Object.entries(p).filter(([, v]) => v != null && v !== "")),
    }).then((r) => r.data),
  analyticsInvoices: (p: DashParams & { day?: string; weekday?: number; product?: string; category?: string }) =>
    api.get<DashInvoiceList>(`${B}/analytics/invoices/`, {
      params: Object.fromEntries(Object.entries(p).filter(([, v]) => v != null && v !== "")),
    }).then((r) => r.data),
  kpis: (year?: number, month?: number) =>
    api.get<{ current: KpiMonth; previous: KpiMonth; deals_without_next_action: number }>(
      `${B}/kpis/`, { params: year ? { year, month } : {} }).then((r) => r.data),
  grades: (q = "") =>
    api.get<{ weights: Record<GradePart, number>; parts: Record<GradePart, string>; rows: GradeRow[] }>(
      `${B}/grades/`, { params: q ? { q } : {} }).then((r) => r.data),
  setGrade: (customer: number, body: { grade: Grade | ""; strategic_score?: number; note?: string }) =>
    api.post<{ grade: Grade | ""; strategic_score: number; score: number | null; suggested: Grade | null }>(
      `${B}/grades/${customer}/`, body).then((r) => r.data),
  settings: () => api.get<Settings>(`${B}/settings/`).then((r) => r.data),
  saveSettings: (data: Partial<Settings>) => api.put<Settings>(`${B}/settings/`, data).then((r) => r.data),

  warehouses: () => api.get<Warehouse[]>(`${B}/warehouses/`).then((r) => r.data),
  saveWarehouse: (data: Partial<Warehouse>, id?: number) =>
    (id ? api.put(`${B}/warehouses/${id}/`, data) : api.post(`${B}/warehouses/`, data)).then((r) => r.data),

  products: (p: Params = {}) =>
    api.get<{ jalali_year: number; jalali_month: number; rows: ProductRow[] }>(`${B}/products/`, { params: clean(p) }).then((r) => r.data),
  saveProfile: (id: number, data: Partial<ProductRow>) => api.put(`${B}/products/${id}/profile/`, data).then((r) => r.data),
  savePriceItem: (product: number, is_official: boolean, price_rial: string, year: number, month: number, day = 1) =>
    api.put(`${B}/price-items/`, { product, is_official, price_rial, year, month, day }).then((r) => r.data),
  priceMonth: (year: number, month: number, day?: number | null) =>
    api.get<PriceMonth>(`${B}/price-sheets/month/`, { params: day ? { year, month, day } : { year, month } }).then((r) => r.data),
  /** Start a new version of the list on `day`, copied from the one in force the day before. */
  copyPriceMonth: (year: number, month: number, day = 1) =>
    api.post<PriceMonth>(`${B}/price-sheets/month/`, { year, month, day }).then((r) => r.data),
  deletePriceVersion: (year: number, month: number, day: number) =>
    api.delete<PriceMonth>(`${B}/price-sheets/month/`, { params: { year, month, day } }).then((r) => r.data),
  importPrices: (file: File, year: number, month: number) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("year", String(year));
    fd.append("month", String(month));
    return api.post<{ sheets: { name: string; rows: number; base_fi_rial: string }[] }>(`${B}/price-sheets/import/`, fd).then((r) => r.data);
  },
  exportPrices: (year: number, month: number, day?: number | null) =>
    api.get(`${B}/price-sheets/export/`, { params: day ? { year, month, day } : { year, month }, responseType: "blob" }).then((r) => r.data as Blob),
  financeReceipts: (status = "pending") =>
    api.get<Receipt[]>(`${B}/finance/receipts/`, { params: { status } }).then((r) => r.data),
  reviewReceipt: (id: number, confirm: boolean, note = "") =>
    api.post<Receipt>(`${B}/finance/receipts/${id}/review/`, { confirm, note }).then((r) => r.data),

  customers: (p: Params = {}) => api.get<CustomerRow[]>(`${B}/customers/`, { params: clean(p) }).then((r) => r.data),
  customer: (id: number) => api.get<CustomerDetail>(`${B}/customers/${id}/`).then((r) => r.data),
  saveAccount: (id: number, data: Partial<CustomerAccount>) =>
    api.put<CustomerAccount>(`${B}/customers/${id}/account/`, data).then((r) => r.data),
  statement: (id: number) =>
    api.get<{ customer: string; entries: StatementEntry[]; balance: Balance }>(`${B}/customers/${id}/statement/`).then((r) => r.data),

  documents: (p: Params = {}) =>
    api.get(`${B}/documents/`, { params: { page_size: 500, ...clean(p) } }).then((r) => rows<DocSummary>(r.data)),
  document: (id: number) => api.get<SalesDoc>(`${B}/documents/${id}/`).then((r) => r.data),
  saveDocument: (data: Record<string, unknown>, id?: number) =>
    (id ? api.patch<SalesDoc>(`${B}/documents/${id}/`, data) : api.post<SalesDoc>(`${B}/documents/`, data)).then((r) => r.data),
  removeDocument: (id: number) => api.delete(`${B}/documents/${id}/`),
  check: (id: number) => api.post<{ checks: CheckItem[] }>(`${B}/documents/${id}/check/`).then((r) => r.data.checks),
  issue: (id: number, override_reason = "") =>
    api.post<SalesDoc>(`${B}/documents/${id}/issue/`, { override_reason }).then((r) => r.data),
  cancel: (id: number, reason: string) =>
    api.post<SalesDoc>(`${B}/documents/${id}/cancel/`, { reason }).then((r) => r.data),
  convert: (id: number) => api.post<SalesDoc>(`${B}/documents/${id}/convert/`).then((r) => r.data),
  makeReturn: (id: number, type: ReturnType = "goods") =>
    api.post<SalesDoc>(`${B}/documents/${id}/make-return/`, { type }).then((r) => r.data),
  closeProforma: (id: number, reason: string) =>
    api.post<SalesDoc>(`${B}/documents/${id}/close/`, { reason }).then((r) => r.data),
  duplicate: (id: number, kind?: DocKind) =>
    api.post<SalesDoc>(`${B}/documents/${id}/duplicate/`, { kind }).then((r) => r.data),
  printData: (id: number) =>
    api.get<{ document: SalesDoc; company: Settings }>(`${B}/documents/${id}/print/`).then((r) => r.data),

  deliveries: (p: Params = {}) =>
    api.get(`${B}/deliveries/`, { params: { page_size: 500, ...clean(p) } }).then((r) => rows<Delivery>(r.data)),
  saveDelivery: (data: Record<string, unknown>, id?: number) =>
    (id ? api.patch<Delivery>(`${B}/deliveries/${id}/`, data) : api.post<Delivery>(`${B}/deliveries/`, data)).then((r) => r.data),
  removeDelivery: (id: number) => api.delete(`${B}/deliveries/${id}/`),
  issueDelivery: (id: number, override_reason = "") =>
    api.post<Delivery>(`${B}/deliveries/${id}/issue/`, { override_reason }).then((r) => r.data),
  cancelDelivery: (id: number, reason: string) =>
    api.post<Delivery>(`${B}/deliveries/${id}/cancel/`, { reason }).then((r) => r.data),

  receipts: (p: Params = {}) =>
    api.get(`${B}/receipts/`, { params: { page_size: 500, ...clean(p) } }).then((r) => rows<Receipt>(r.data)),
  saveReceipt: (data: Record<string, unknown>, id?: number) =>
    (id ? api.patch<Receipt>(`${B}/receipts/${id}/`, data) : api.post<Receipt>(`${B}/receipts/`, data)).then((r) => r.data),
  allocate: (id: number, allocations: "auto" | { invoice: number; amount_rial: string }[]) =>
    api.post<Receipt>(`${B}/receipts/${id}/allocate/`, { allocations }).then((r) => r.data),
  receivablesWipeInfo: () =>
    api.get<ReceivablesWipeInfo>(`${B}/receivables/wipe/`).then((r) => r.data),
  receivablesWipe: (parts: string[], confirm: string) =>
    api.post<ReceivablesWipeInfo & { removed: Record<string, number> }>(
      `${B}/receivables/wipe/`, { parts, confirm }).then((r) => r.data),
  receivablesReload: () =>
    api.post<ReceivablesWipeInfo & { report: string[] }>(`${B}/receivables/wipe/`, { reload: true })
      .then((r) => r.data),
  receivableSources: () =>
    api.get<ReceivableSources>(`${B}/receivables/sources/`).then((r) => r.data),
  customerReceivableSources: (customer: number) =>
    api.get<CustomerReceivableSources>(`${B}/receivables/sources/`, { params: { customer } }).then((r) => r.data),
  receivables: (p: Params = {}) =>
    api.get<{ rows: ReceivableRow[]; totals: Record<string, string>; grace_hours: number }>(
      `${B}/receivables/`, { params: clean(p) }).then((r) => r.data),
  ledgerReceivables: (p: Params = {}) =>
    api.get<LedgerReport>(`${B}/ledger/receivables/`, { params: clean(p) }).then((r) => r.data),
  ledgerExport: (p: Params = {}) =>
    api.get(`${B}/ledger/receivables/export/`, { params: clean(p), responseType: "blob" }).then((r) => r.data as Blob),
  ledgerPreview: (file: File, book: LedgerBook, customer?: number | null) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("book", book);
    if (customer) fd.append("customer", String(customer));
    return api.post<{ file: string; parsed: LedgerParsed; suggestions: { id: number; name: string }[];
      replaces?: { rows: number; imported_at: string; last_date: string | null; source_file: string } | null }>(
      `${B}/ledger/preview/`, fd).then((r) => r.data);
  },
  ledgerImport: (file: File, book: LedgerBook, customer: number, party_code = "") => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("book", book);
    fd.append("customer", String(customer));
    if (party_code) fd.append("party_code", party_code);
    return api.post<{ account: number; name: string; balance: string; reconciled: boolean; issues: LedgerIssue[];
      parsed: LedgerParsed }>(`${B}/ledger/import/`, fd).then((r) => r.data);
  },
  ledgerCollectionsImport: (file: File, book: LedgerBook) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("book", book);
    return api.post<{ sheet: string; as_of: string | null; matched: number; created: number;
      unmatched: { code: string; name: string; balance: number | null }[];
      sheets: { sheet: string; book: LedgerBook; matched: number;
        unmatched: { code: string; name: string; balance: number | null }[] }[] }>(
      `${B}/ledger/collections-import/`, fd).then((r) => r.data);
  },
  /** A book's whole «بدهکاران تجاری» export; `preview` reads it and saves nothing. */
  ledgerBookImport: (file: File, book: LedgerBook, preview = false) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("book", book);
    if (preview) fd.append("preview", "1");
    return api.post<LedgerBookImportResult>(`${B}/ledger/book-import/`, fd).then((r) => r.data);
  },
  addLedgerAdjustment: (account: number, body: { date: string; amount: number; reason: string }) =>
    api.post<LedgerAdjustment>(`${B}/ledger/accounts/${account}/adjustments/`, body).then((r) => r.data),
  saveLedgerAdjustment: (id: number, body: Partial<{ date: string; amount: number; reason: string }>) =>
    api.patch<LedgerAdjustment>(`${B}/ledger/adjustments/${id}/`, body).then((r) => r.data),
  removeLedgerAdjustment: (id: number) => api.delete(`${B}/ledger/adjustments/${id}/`),
  ledgerChanges: () =>
    api.get<{ window_hours: number; can_manage: boolean; changes: LedgerChange[] }>(`${B}/ledger/changes/`)
      .then((r) => r.data),
  ledgerUndo: (id: number) =>
    api.post<{ id: number; message: string }>(`${B}/ledger/changes/${id}/undo/`).then((r) => r.data),
  ledgerIgnore: (ids: number[], ignored: boolean, note = "") =>
    api.post<{ changed: number; ignored: boolean }>(`${B}/ledger/accounts/ignore/`, { ids, ignored, note })
      .then((r) => r.data),
  ledgerAccount: (id: number, as_of?: string) =>
    api.get<LedgerDetail>(`${B}/ledger/accounts/${id}/`, { params: clean({ as_of }) }).then((r) => r.data),
  saveLedgerAccount: (id: number, data: { note?: string; marketer?: string; party_code?: string; ignored_note?: string;
                                         customer?: number | null }) =>
    api.patch(`${B}/ledger/accounts/${id}/`, data).then((r) => r.data),
  removeLedgerAccount: (id: number) => api.delete(`${B}/ledger/accounts/${id}/`),
  ledgerCustomerExport: (customer: number, as_of?: string) =>
    api.get(`${B}/ledger/customers/${customer}/export/`, { params: clean({ as_of }), responseType: "blob" })
      .then((r) => r.data as Blob),
  sayad: (id: number, registered: boolean) =>
    api.post<Receipt>(`${B}/receipts/${id}/sayad/`, { registered }).then((r) => r.data),
  quote: (p: { product: number; grammage?: number | null; official?: boolean; quantity?: string | number; customer?: number | null; date?: string }) =>
    api.get<Quote>(`${B}/quote/`, { params: clean({ ...p, official: p.official === false ? "0" : "1" }) }).then((r) => r.data),
  savePriceSheet: (id: number, data: Partial<PriceSheet>) =>
    api.patch<PriceSheet>(`${B}/price-sheets/${id}/`, data).then((r) => r.data),
  costs: (p: Params = {}) =>
    api.get<{ jalali_year: number; jalali_month: number; rows: CostRow[] }>(`${B}/accounting-costs/`, { params: clean(p) }).then((r) => r.data),
  saveCost: (product: number, grammage: number, cost_rial: string, year: number, month: number, day = 1) =>
    api.put(`${B}/accounting-costs/`, { product, grammage, cost_rial, year, month, day }).then((r) => r.data),
  importCosts: (file: File, year: number, month: number, confirm = false, createMissing = false) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("year", String(year));
    fd.append("month", String(month));
    if (confirm) fd.append("confirm", "1");
    if (createMissing) fd.append("create_missing", "1");
    return api.post<CostImportResult>(`${B}/accounting-costs/import/`, fd).then((r) => r.data);
  },
  commission: (year?: number, month?: number) =>
    api.get<CommissionSheet>(`${B}/commission/`, { params: clean({ year, month }) }).then((r) => r.data),
  approveCommission: (year: number, month: number, reopen = false) =>
    api.post<CommissionSheet>(`${B}/commission/approve/`, { year, month, reopen }).then((r) => r.data),
  overrideCommission: (line: number, rate_pct: string | null, reason: string) =>
    api.post<CommissionSheet>(`${B}/commission/override/`, { line, rate_pct, reason }).then((r) => r.data),
  saveTiers: (tiers: CommissionTier[]) =>
    api.put<CommissionTier[]>(`${B}/commission/tiers/`, { tiers }).then((r) => r.data),
  /** Finance's commission workbook back with «قیمت نهایی کاغذ» filled from the price lists. */
  fillCommissionWorkbook: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return api.post<CommissionFillResult>(`${B}/commission/fill-workbook/`, fd).then((r) => r.data);
  },
  exportCommission: (year: number, month: number) =>
    api.get(`${B}/commission/export/`, { params: { year, month }, responseType: "blob" }).then((r) => r.data as Blob),
  chequeStatus: (id: number, cheque_status: string) =>
    api.post<Receipt>(`${B}/receipts/${id}/cheque-status/`, { cheque_status }).then((r) => r.data),
  cancelReceipt: (id: number, reason: string) =>
    api.post<Receipt>(`${B}/receipts/${id}/cancel/`, { reason }).then((r) => r.data),

  salesList: (p: Params = {}) =>
    api.get<{ rows: SalesListRow[]; totals: Record<string, string>; by_salesperson: { name: string; net_rial: string }[] }>(
      `${B}/sales-list/`, { params: clean(p) }).then((r) => r.data),
  exportSalesList: (p: Params = {}) =>
    api.get(`${B}/sales-list/export/`, { params: clean(p), responseType: "blob" }).then((r) => r.data as Blob),
};
