/** انبار API — /api/stock/. */
import api from "./client";

export type Store = "tehran" | "factory";
export type Kind = "roll" | "label" | "ribbon";
export const STORES: { code: Store; label: string; short: string }[] = [
  { code: "tehran", label: "انبار تهران", short: "تهران" }, { code: "factory", label: "انبار کارخانه", short: "کارخانه" },
];
export const storeLabel = (s: Store, short = false) => STORES.find((x) => x.code === s)![short ? "short" : "label"];

export interface Sums { on_hand: number; held: number; free: number; low: boolean }
export interface Lot {
  id: number; store: Store; carton_type: string; per_carton: number | null; origin: string;
  on_hand: number; held: number; free: number;
}
export interface Spec {
  kind: Kind; width_mm: number | null; length_m: number | null; height_mm: number | null; label_rows: number | null;
  labels_per_roll: number | null; grammage: number | null; paper: string; design: string; model: string;
  core_mm: number | null; name: string;
}
export interface StockItem extends Spec {
  id: number; title: string; note: string; min_tehran: number | null; min_factory: number | null;
  lots: Lot[]; tehran: Sums; factory: Sums;
}
export type Rights = Record<Store, boolean>;
export interface Home {
  /** The module's own switch; off, everything below is empty. */
  on: boolean; can_switch: boolean;
  rights: Rights; items: StockItem[]; attention: number;
  stores: { code: Store; label: string; counted: boolean; live_at: string | null }[];
}
export interface OrderRef { sheet: number | null; text: string; customer: string }
export interface Move {
  id: number; kind: string; kind_label: string; qty: number; date: string; at: string; by: string; note: string;
  order: OrderRef | null; store: Store; lot: number; item: number; title: string; carton_type: string; per_carton: number | null;
}
export interface ItemDetail extends StockItem {
  rights: Rights; moves: Move[];
  holds: { id: number; lot: number; store: Store; qty: number; order: OrderRef; signed: boolean }[];
}
export type Attention =
  | { type: "ready" | "gone"; dispatch: number; store: Store; qty: number; short: number; order: OrderRef; title: string; carton_type: string; shipped_on: string | null }
  | { type: "negative"; store: Store; item: number; lot: number; title: string; on_hand: number; held: number }
  | { type: "low"; store: Store; item: number; title: string; free: number; min: number };
export interface Offer extends Lot { title: string; level: "same" | "similar" | ""; diff: string[]; picked: number }
export interface Found { title: string; paper: string; diff: string[]; tehran: number; factory: number; cartons: string[] }
export interface Answer {
  ready: boolean; level: "same" | "similar" | ""; tehran: number; factory: number; same: Found[]; similar: Found[];
}
export interface Check { stores: Store[]; rows: Record<string, Answer> }
export interface StockOptions {
  paper: string[]; material: Record<"label" | "ribbon", string[]>; design: string[]; model: string[]; carton: string[]; origin: string[];
}

export const stockApi = {
  async home(): Promise<Home> { return (await api.get("/stock/")).data; },
  async options(): Promise<StockOptions> { return (await api.get("/stock/options/")).data; },
  async item(id: number): Promise<ItemDetail> { return (await api.get(`/stock/items/${id}/`)).data; },
  async editItem(id: number, body: Record<string, unknown>): Promise<{ id: number }> {
    return (await api.patch(`/stock/items/${id}/`, body)).data;
  },
  async receive(body: Record<string, unknown>): Promise<{ item: number; qty: number }> {
    return (await api.post("/stock/receive/", body)).data;
  },
  async lot(id: number, action: "count" | "out" | "transfer", body: Record<string, unknown>) {
    await api.post(`/stock/lots/${id}/${action}/`, body);
  },
  async moves(params: Record<string, string>): Promise<{ moves: Move[]; more: boolean; kinds: { value: string; label: string }[] }> {
    return (await api.get("/stock/moves/", { params })).data;
  },
  async attention(): Promise<Attention[]> { return (await api.get("/stock/attention/")).data; },
  async offers(dispatch: number): Promise<Offer[]> { return (await api.get(`/stock/loads/${dispatch}/`)).data; },
  async assign(dispatch: number, lots: { lot: number; qty: number }[]) { await api.post(`/stock/loads/${dispatch}/assign/`, { lots }); },
  async settle(dispatch: number, note: string) { await api.post(`/stock/loads/${dispatch}/settle/`, { note }); },
  async turn(on: boolean) { await api.post("/stock/switch/", { on }); },
  async start(store: Store) { await api.post(`/stock/stores/${store}/live/`); },
  async check(body: { rows: unknown[] } | { lines: number[] }): Promise<Check> { return (await api.post("/stock/check/", body)).data; },
};

/** «۲۷ کارتن ۷۰تایی + ۵ رول» */
export function cartonsText(qty: number, per: number | null, fa: (n: number) => string): string {
  if (!per || qty <= 0) return "";
  const full = Math.floor(qty / per), loose = qty % per;
  return [full ? `${fa(full)} کارتن ${fa(per)}تایی` : "", loose ? `${fa(loose)} رول خرد` : ""].filter(Boolean).join(" + ");
}
