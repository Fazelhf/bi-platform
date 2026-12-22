/**
 * سفارش و تولید API — the signed order form, its rows' signatures,
 * production jobs and dispatches.
 */
import api from "./client";

export type Stage =
  | "draft" | "sales" | "support" | "ceo" | "execution"
  | "done" | "revision" | "rejected" | "cancelled";

/** What a row orders; labels and ribbons share «فرم لیبل». */
export type Item = "roll" | "label" | "ribbon";
export type FormKind = "roll" | "label";

export interface Allocation { factory: number; tehran: number; produce: number }

export interface LineEvent {
  id: number; action: string; action_label: string; stage: string;
  actor: string; actor_id?: number | null; as_role: string; note: string; changes: Record<string, any>; at: string;
}

export interface JobOutput { id: number; date: string; qty: number; shift: string; note: string; by: string }

export interface LineBrief {
  /** A label or a ribbon: پشتیبانی buys it in, the factory has no part in it. */
  bought: boolean;
  /** Planned and recorded on برنامه تولید; not so for what is bought in, or a demo row. */
  on_plan: boolean;
  id: number; sheet: number; sheet_number: string; is_demo: boolean; row: number; spec: string;
  /** The product name exactly as recorded; the row's size when the name says another. */
  title: string; other_size: string;
  product_label: string; rolls: number; customer_name: string; marketer_name: string;
  priority: string; priority_label: string; due_date: string | null;
  stage: Stage; stage_label: string; print_text: string; carton_type: string;
  per_carton: number | null; cartons: number | null;
}

/** One part of what is still to come. `planned: false` = no نوبت covers it yet. */
export interface Part { qty: number; date: string | null; night: boolean; planned: boolean; late: boolean }

export interface Job {
  id: number; number: string; plan_no: string; process: "slitting" | "print"; qty: number; status: string; status_label: string;
  machine: number | null; machine_name: string; planned_date: string | null; sequence: number;
  started_at: string | null; finished_at: string | null; note: string; produced: number;
  /** It has a نوبت on برنامه تولید. */
  has_runs: boolean;
  outputs: JobOutput[]; line?: LineBrief;
}

export interface Dispatch {
  id: number; source: string; source_label: string; from_production: boolean; qty: number;
  status: string; status_label: string;
  /** مدیر فروش's word on a ready load: waiting, ok («ارسال شود») or held. */
  release: "waiting" | "ok" | "held"; release_label: string; hold_note: string;
  /** What this user may do with it now. */
  can: ("release" | "ship" | "deliver" | "edit" | "undo")[];
  planned_on: string | null; shipped_on: string | null; delivered_on: string | null;
  carrier: string; note: string; created_at: string; line?: LineBrief;
}

export interface Line extends LineBrief {
  product: number | null; item: Item; item_label: string;
  width_mm: number | null; length_m: number | null;
  /** Labels: height, «سه ردیفه», labels on a roll. */
  height_mm: number | null; label_rows: number | null; labels_per_roll: number | null;
  grammage: number | null; paper_type: string; print_type: string;
  customer: number | null; marketer: number | null; settlement: string; note: string;
  stage_since: string | null; allocation: Allocation;
  progress: { to_produce: number; produced: number; shipped: number; delivered: number };
  /** Rolls closed short that پشتیبانی has not decided on; those customers went without. */
  shortage: number; qty_waived: number;
  /** By when the factory says the rest is ready; null = not said, or nothing left to make. */
  ready_by: string | null;
  /** What is still to be made, or to arrive: how many by when. */
  parts: Part[];
  track_label: string; waiting_for: string[]; my_role: string | null;
  /** What the row needs from this user now; empty = not their turn. */
  todo: ("sign" | "revise" | "supply" | "make" | "release" | "ship" | "shortage")[];
  can_make: boolean; can_finish: boolean; can_decide: boolean; created_by_name: string; channel: string; channel_label: string;
  submitted_at: string | null;
  /** Whose order: the row's بازاریاب, else who entered it. */
  rep: string;
  /** Times sent back; and whether it was ever sent back or rejected. */
  returns: number; was_back: boolean;
  editable: boolean; can_cancel: boolean;
  /** مدیر سامانه only: the earlier stages this row can be sent back to. */
  back_to: { value: string; label: string }[];
  events?: LineEvent[]; jobs?: Job[]; dispatches?: Dispatch[];
}

export interface SheetSummary {
  id: number; number: string; is_demo: boolean; form: FormKind; form_label: string;
  channel: string; channel_label: string;
  created_by: { id: number; name: string }; sales_manager: { id: number; name: string } | null;
  submitted_at: string | null; created_at: string; note: string; line_count: number;
  rolls: number; customers: string[]; stages: { stage: Stage; label: string; count: number }[];
}

export interface Sheet extends SheetSummary {
  lines: Line[]; editable: boolean;
  /** Signer id → their handwritten signature (data-URL), for the printed form. */
  signatures?: Record<string, string>;
}

export interface Me {
  can_create: boolean;
  /** Where they may enter a sheet, their own first. */
  channels: { value: string; label: string }[];
  /** Their one channel; null for someone outside sales. */
  channel: string | null;
  is_ceo: boolean; is_support: boolean; is_factory: boolean; can_plan: boolean;
  rights: { edit: boolean; record: boolean; manage: boolean; shortage: boolean };
  /** «فروش نمابر مهر» is open to them. */
  sees_private: boolean;
  sales_manager: { id: number; name: string } | null; sees_all: boolean;
  /** First signer for each channel the sheet can be in. */
  sales_managers?: Record<string, { id: number; name: string } | null>;
}

export interface Options {
  machines: { id: number; name: string; kind: string }[];
  priorities: { value: string; label: string }[];
  stages: { value: Stage; label: string }[];
  sources: { value: string; label: string }[];
  presets: Record<"paper_type" | "print_type" | "carton_type" | "settlement", string[]>;
  label_presets: Record<"label" | "ribbon", string[]>;
  marketers: { id: number; name: string; channels: string[] }[];
  grammages: number[];
}

export interface ProductHit {
  id: number; label: string; width_mm: number | null; length_m: number | null; print_type: string;
  item?: Item; height_mm?: number | null; label_rows?: number | null; labels_per_roll?: number | null; paper_type?: string;
  last: { grammage: number | null; paper_type: string; carton_type: string; per_carton: number | null } | null;
}

export interface CustomerHit {
  id: number; name: string; city: string; owner: number | null; owner_name: string; payment_terms: string;
}

export interface Inbox {
  sheets: (SheetSummary & { lines: Line[] })[];
  review_count: number; drafts: number; total: number;
}

export interface Summary {
  stages: { stage: Stage; label: string; count: number; rolls: number }[];
  late_reviews: (LineBrief & { stage_since: string; waiting_for: string[] })[];
  jobs: Record<string, { count: number; rolls: number }>;
  ready_rolls: number; in_transit_rolls: number; produced_month: number; delivered_month: number;
}

export interface ReportEvent {
  id: number; line: number; sheet: number; sheet_number: string; row: number; at: string;
  action: string; action_label: string; actor: string; as_role: string; note: string;
  customer_name: string; rep: string; stage: Stage; stage_label: string;
}

export interface Report {
  rows: number; rolls: number;
  reps: {
    rep: string; rows: number; rolls: number; open: number; done: number; back: number;
    returns: number; rejected: number; cancelled: number; days_to_sign: number | null;
  }[];
  stages: { stage: Stage; label: string; rows: number; rolls: number }[];
  channels: { channel: string; label: string; rows: number; rolls: number }[];
  sees_private: boolean;
  events: ReportEvent[]; event_count: number; back: ReportEvent[]; rep_names: string[];
}

export interface Decision {
  line: number; action: "approve" | "reject" | "revision"; note?: string;
  /** پشتیبانی answers for انبار تهران only; the rest is the factory's. */
  allocation?: { tehran: number };
}

let optionsCache: Promise<Options> | null = null;
let meCache: Promise<Me> | null = null;

export const ordersApi = {
  me(): Promise<Me> {
    return (meCache ??= api.get("/orders/me/").then((r) => r.data));
  },
  options(): Promise<Options> {
    return (optionsCache ??= api.get("/orders/options/").then((r) => r.data));
  },
  async products(q: string, form: FormKind = "roll"): Promise<ProductHit[]> {
    return (await api.get("/orders/products/", { params: { q, form } })).data;
  },
  async customers(q: string): Promise<CustomerHit[]> {
    return (await api.get("/orders/customers/", { params: { q } })).data;
  },
  async summary(): Promise<Summary> {
    return (await api.get("/orders/summary/")).data;
  },
  async report(params: Record<string, string>): Promise<Report> {
    return (await api.get("/orders/report/", { params })).data;
  },
  async reportExcel(params: Record<string, string>): Promise<Blob> {
    return (await api.get("/orders/report/excel/", { params, responseType: "blob" })).data;
  },
  async inbox(): Promise<Inbox> {
    return (await api.get("/orders/inbox/")).data;
  },
  async sheets(params: Record<string, string> = {}): Promise<SheetSummary[]> {
    return (await api.get("/orders/sheets/", { params })).data;
  },
  async sheet(id: number | string): Promise<Sheet> {
    return (await api.get(`/orders/sheets/${id}/`)).data;
  },
  async createSheet(body: any): Promise<Sheet> {
    return (await api.post("/orders/sheets/", body)).data;
  },
  async updateSheet(id: number, body: any): Promise<Sheet> {
    return (await api.patch(`/orders/sheets/${id}/`, body)).data;
  },
  async deleteSheet(id: number) {
    await api.delete(`/orders/sheets/${id}/`);
  },
  async submit(id: number): Promise<Sheet> {
    return (await api.post(`/orders/sheets/${id}/submit/`)).data;
  },
  async decide(items: Decision[]) {
    return (await api.post("/orders/decide/", { items })).data;
  },
  async cancelLine(id: number, note: string): Promise<Sheet> {
    return (await api.post(`/orders/lines/${id}/cancel/`, { note })).data;
  },
  async sendBack(id: number, stage: string, note: string): Promise<Sheet> {
    return (await api.post(`/orders/lines/${id}/back/`, { stage, note })).data;
  },
  async lines(params: Record<string, string> = {}): Promise<Line[]> {
    return (await api.get("/orders/lines/", { params })).data;
  },
  async dispatches(params: Record<string, string> = {}): Promise<Dispatch[]> {
    return (await api.get("/orders/dispatches/", { params })).data;
  },
  /** کارخانه: how many are in its store, and by when the rest is made (پشتیبانی: bought). */
  async supply(lineId: number, body: { stock: number; date?: string }): Promise<Sheet> {
    return (await api.post(`/orders/lines/${lineId}/supply/`, body)).data;
  },
  /** کارخانه: «تولید شد» on a row, without برنامه تولید; پشتیبانی: «رسید». */
  async produced(lineId: number, body: { qty: number; date?: string; note?: string; client_key?: string; confirm?: boolean }): Promise<Sheet> {
    return (await api.post(`/orders/lines/${lineId}/produced/`, body)).data;
  },
  /** پشتیبانی: what becomes of the rolls the factory closed short. */
  async shortage(lineId: number, body: { action: "produce" | "stock" | "waive"; qty?: number; source?: string; note?: string }): Promise<Sheet> {
    return (await api.post(`/orders/lines/${lineId}/shortage/`, body)).data;
  },
  async dispatchAction(id: number, action: string, body: any = {}): Promise<Dispatch> {
    return (await api.post(`/orders/dispatches/${id}/${action}/`, body)).data;
  },
};

/** Server error → one readable line. */
export function errorText(e: any): string {
  const d = e?.response?.data;
  if (!d) return "خطا در ارتباط با سرور";
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.join("، ");
  if (d.detail) return d.detail;
  return Object.entries(d)
    .filter(([k]) => k !== "row")
    .map(([, v]) => (Array.isArray(v) ? v.join("، ") : String(v)))
    .join("\n") + (d.row ? ` (ردیف ${d.row})` : "");
}

export const STAGE_CLASS: Record<string, string> = {
  draft: "bg-slate-100 text-slate-600",
  sales: "bg-amber-50 text-amber-700",
  support: "bg-amber-50 text-amber-700",
  ceo: "bg-violet-50 text-violet-700",
  execution: "bg-sky-50 text-sky-700",
  done: "bg-emerald-50 text-emerald-700",
  revision: "bg-orange-50 text-orange-700",
  rejected: "bg-red-50 text-red-600",
  cancelled: "bg-slate-100 text-slate-400",
};

export const DISPATCH_CLASS: Record<string, string> = {
  ready: "bg-amber-50 text-amber-700",
  shipped: "bg-sky-50 text-sky-700",
  delivered: "bg-emerald-50 text-emerald-700",
  cancelled: "bg-slate-100 text-slate-400",
};
