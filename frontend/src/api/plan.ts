/** برنامه تولید API — /api/orders/plan/. */
import api from "./client";
import { confirm, toast } from "@/composables/useUi";
import { errorText } from "./orders";
import { faDigits } from "@/utils/jalali";

export type Process = "slitting" | "print";

export interface Rights { edit: boolean; record: boolean; manage: boolean; shortage: boolean }

export interface PlanJob {
  id: number; number: string; plan_no: string; process: Process; unit: string;
  status: string; status_label: string; qty: number; produced: number; remaining: number; over: number;
  /** Done in the old Excel, which has no figure for what was made. */
  unmeasured: boolean; from_excel: boolean;
  title: string; customer_name: string; line: number | null; sheet: number | null;
  order_number: string; row: number | null; order_qty: number | null;
  priority: string; priority_label: string; due_date: string | null;
  /** By when the factory said, on the order row, that it is made. */
  promised: string | null;
  paper: number | null; paper_name: string; carton: number | null; carton_name: string;
  order_paper: string; order_carton: string; per_carton: number | null; print_text: string;
  print_design: string; color_count: number | null; note: string; no_order_reason: string;
}

export interface QueueJob extends PlanJob {
  ordered_on: string | null; order_stage: string; from_factory: number; from_tehran: number;
}

export interface QueueLine {
  line: number; sheet: number; order_number: string; row: number; title: string; customer_name: string;
  order_qty: number; print_text: string; priority: string; priority_label: string; due_date: string | null;
  shortage?: number;
}

export interface Queue { new: QueueJob[]; rest: PlanJob[]; short: QueueLine[]; orders: QueueLine[] }

export interface Run {
  id: number; job: number; date: string; machine: number; machine_name: string;
  shift: string; shift_label: string; sequence: number; target_qty: number | null; note: string;
  updated_at: string; start: number; actual: number; remaining: number; recorded: boolean;
}

export interface JobDetail extends PlanJob {
  started_at: string | null; finished_at: string | null; finished_by: string; finish_reason: string;
  cancel_reason: string; outside_runs: number; runs: Run[]; same_plan_no: string[]; print_open: boolean;
  outputs: {
    id: number; run: number | null; date: string; shift: string; qty: number; note: string; by: string; at: string;
    voided: boolean; voided_by: string; void_reason: string;
  }[];
  history: { id: number; at: string; by: string; label: string; text: string }[];
}

export interface PlanOption { id: number; kind: "paper" | "carton"; name: string; is_active: boolean; sort_order: number }
export interface Machine { id: number; name: string; kind: string; is_active: boolean; used: boolean }
export interface PlanOptions {
  rights: Rights; machines: Machine[]; shifts: { value: string; label: string }[];
  options: PlanOption[]; settings: { over_policy: string; over_tolerance_pct: number };
}

export interface Dashboard {
  unit: string; from: string; to: string; by: string;
  kpi: {
    jobs: number; waiting: number; scheduled: number; running: number; done: number;
    planned: number; produced: number; remaining: number; made_in_range: number; fulfilment_pct: number | null;
  };
  times: { label: string; target: number; on_target: number; actual: number }[];
  machines: { label: string; target: number; on_target: number; actual: number }[];
  untargeted: number;
  differences: { date: string; shift: string; machine: string; form: number; plan: number }[];
}

/** What the factory's Excel would add, or has added. */
export interface ExcelReport {
  cells: number; jobs: number; runs: number; updated: number; done: number; open: number; repeated: number;
  no_number: number; no_qty: number; from: string; to: string; saved: boolean;
}

export type Grid = { runs: Run[]; jobs: Record<number, PlanJob>; capped: boolean };

const U = "/orders/plan";
const body = async <T>(r: Promise<{ data: T }>) => (await r).data;

export const planApi = {
  options: () => body<PlanOptions>(api.get(`${U}/options/`)),
  addOption: (kind: string, name: string) => body<PlanOptions>(api.post(`${U}/options/`, { kind, name })),
  setOption: (id: number, b: Partial<PlanOption>) => body(api.patch(`${U}/options/${id}/`, b)),
  dropOption: (id: number) => api.delete(`${U}/options/${id}/`),
  setSettings: (b: PlanOptions["settings"]) => body(api.patch(`${U}/settings/`, b)),

  excel: (file: File, save: boolean) => {
    const f = new FormData();
    f.append("file", file);
    if (save) f.append("save", "1");
    return body<ExcelReport>(api.post(`${U}/excel/`, f));
  },

  queue: (process: Process) => body<Queue>(api.get(`${U}/queue/`, { params: { process } })),
  runs: (params: Record<string, string>) => body<Grid>(api.get(`${U}/runs/`, { params })),
  dashboard: (params: Record<string, string>) => body<Dashboard>(api.get(`${U}/dashboard/`, { params })),

  jobs: (process: Process) => body<PlanJob[]>(api.get(`${U}/jobs/`, { params: { process } })),
  job: (id: number) => body<JobDetail>(api.get(`${U}/jobs/${id}/`)),
  createJob: (b: any) => body<JobDetail>(api.post(`${U}/jobs/`, b)),
  editJob: (id: number, b: any) => body<JobDetail>(api.patch(`${U}/jobs/${id}/`, b)),
  deleteJob: (id: number) => api.delete(`${U}/jobs/${id}/`),
  act: (id: number, action: string, b: any = {}) => body<JobDetail>(api.post(`${U}/jobs/${id}/${action}/`, b)),

  editRun: (id: number, b: any) => body<JobDetail>(api.patch(`${U}/runs/${id}/`, b)),
  deleteRun: (id: number) => api.delete(`${U}/runs/${id}/`),
  output: (runId: number, b: any) => body<JobDetail>(api.post(`${U}/runs/${runId}/output/`, b)),
  editOutput: (id: number, b: any) => body<JobDetail>(api.patch(`${U}/outputs/${id}/`, b)),
  voidOutput: (id: number, note: string) => body<JobDetail>(api.post(`${U}/outputs/${id}/void/`, { note })),
};

/**
 * Run a write. The server answers 409 «confirm» to what needs an explicit
 * yes (a surplus, a job closed short): ask, then send the same body again
 * with `confirm`. Gives null when the person said no or it failed, with the
 * reason already shown.
 */
export async function attempt<T>(send: (extra: { confirm?: boolean }) => Promise<T>, done?: string): Promise<T | null> {
  try {
    let out: T;
    try {
      out = await send({});
    } catch (e: any) {
      const d = e?.response?.data;
      if (e?.response?.status !== 409 || String(d?.code) !== "confirm") throw e;
      if (!(await confirm({ message: faDigits(errorText(e)), okText: "بله، ثبت شود" }))) return null;
      out = await send({ confirm: true });
    }
    if (done) toast.success(done);
    return out;
  } catch (e) {
    toast.error(faDigits(errorText(e)));
    return null;
  }
}

/** Blue planned, yellow in progress, green completed. */
export const RUN_CLASS: Record<string, string> = {
  queued: "bg-slate-100 text-slate-600",
  scheduled: "bg-blue-50 text-blue-700",
  running: "bg-yellow-50 text-yellow-800",
  done: "bg-green-50 text-green-700",
  cancelled: "bg-slate-100 text-slate-400",
};

/** The lines a process runs on: the press prints, the cutters slit. */
export const machinesOf = (o: PlanOptions | null, p: Process) =>
  (o?.machines ?? []).filter((m) => (m.kind === "print") === (p === "print"));

/** randomUUID needs https; the factory may open the site over plain http. */
export function newKey(): string {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
