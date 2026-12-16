import { MONTH_NAMES, WEEKDAY_NAMES, faDigits, isoToJalali, jalaliLabel, jalaliToIso, monthLength } from "@/utils/jalali";

const pad = (n: number) => String(n).padStart(2, "0");
const parse = (iso: string) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
const toIso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

export function addDays(iso: string, n: number): string {
  const d = parse(iso);
  d.setDate(d.getDate() + n);
  return toIso(d);
}

/** The شنبه that begins this day's week. */
export const saturdayOf = (iso: string) => addDays(iso, -((parse(iso).getDay() + 1) % 7));

export function daysBetween(from: string, to: string): string[] {
  const out: string[] = [];
  for (let d = from; d <= to && out.length < 400; d = addDays(d, 1)) out.push(d);
  return out;
}

const LONG = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"];
const weekday = (iso: string) => (parse(iso).getDay() + 1) % 7;
export const dayLong = (iso: string) => `${LONG[weekday(iso)]} ${jalaliLabel(iso)}`;
export function dayShort(iso: string): string {
  const j = isoToJalali(iso)!;
  return `${WEEKDAY_NAMES[weekday(iso)]} ${faDigits(pad(j.jy % 100))}/${faDigits(pad(j.jm))}/${faDigits(pad(j.jd))}`;
}

/** «شنبه» and «۲۱ آذر», apart — for a narrow day column. */
export function dayParts(iso: string): { weekday: string; date: string } {
  return { weekday: LONG[weekday(iso)], date: faDigits(isoToJalali(iso)!.jd) };
}

/** The first and last day of this day's Jalali month. */
export function monthOf(iso: string): [string, string] {
  const { jy, jm } = isoToJalali(iso)!;
  return [jalaliToIso({ jy, jm, jd: 1 }), jalaliToIso({ jy, jm, jd: monthLength(jy, jm) })];
}

/** «آذر ۱۴۰۵», «۲۱ تا ۲۷ آذر ۱۴۰۵» or «۲۹ آذر تا ۵ دی ۱۴۰۵». */
export function spanLabel(from: string, to: string): string {
  const [a, b] = [isoToJalali(from)!, isoToJalali(to)!];
  const end = `${MONTH_NAMES[b.jm - 1]} ${b.jy}`;
  if (a.jm !== b.jm) return faDigits(`${a.jd} ${MONTH_NAMES[a.jm - 1]} تا ${b.jd} ${end}`);
  return faDigits(a.jd === 1 && b.jd === monthLength(b.jy, b.jm) ? end : `${a.jd} تا ${b.jd} ${end}`);
}
