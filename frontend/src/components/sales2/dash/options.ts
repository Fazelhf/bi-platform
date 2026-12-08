/**
 * Chart options for the فروش ۲ channel dashboards.
 *
 * Every builder takes plain numbers in Rial and a `fmt` pair from useMoney —
 * `toUnit` turns Rial into the display unit for the axis, `compact` labels a
 * number already in that unit — so ریال/تومان switches every chart at once.
 */
import type { EChartsOption } from "@/lib/echarts";
import { graphic } from "@/lib/echarts";
import { AXIS, TOOLTIP, labelColor, mutedColor, seriesColor, surfaceColor } from "@/components/charts/theme";
import type { DashData, DashRep, DashTrend } from "@/api/sales2";

export interface Fmt {
  toUnit: (v: number) => number;
  compact: (v: number, withUnit?: boolean) => string;
}

export const CHANNEL_COLOR: Record<string, string> = {
  team: "#3b6fed", b2b: "#8b5cf6", organizational: "#10b981",
};
export const CHANNEL_LABEL: Record<string, string> = {
  all: "همه‌ی کانال‌ها", team: "فروش همکار", b2b: "فروش B2B", organizational: "فروش بانکی",
};
export const WEEKDAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"];

const FA = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
export const faNum = (n: number | null | undefined) => (n == null ? "—" : FA.format(n));
export const faPct = (n: number | null | undefined) => (n == null ? "—" : `${FA.format(n)}٪`);

function grad(hex: string, top = 0.15): any {
  return new graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: hex },
    { offset: 1, color: hex + Math.round(top * 255).toString(16).padStart(2, "0") },
  ]);
}
function gradH(hex: string): any {
  return new graphic.LinearGradient(1, 0, 0, 0, [
    { offset: 0, color: hex },
    { offset: 1, color: hex + "99" },
  ]);
}
// Tooltips stay a moment after the pointer leaves, so moving towards one does
// not make it vanish under the cursor.
const tip = (extra: object = {}) => ({ ...TOOLTIP, confine: true, hideDelay: 250, transitionDuration: 0.15, ...extra });
const legend = (extra: object = {}) => ({
  top: 0, itemWidth: 10, itemHeight: 10, icon: "roundRect",
  textStyle: { fontSize: 11, color: mutedColor() }, ...extra,
});
/**
 * A month axis: the month's name, with the full year only on the first month
 * and wherever the year turns (not «فروردین 05»). The category values stay
 * the server's labels, which is what a click hands back.
 */
function monthAxis(trend: { label: string; jy: number; jm: number }[]) {
  return {
    ...AXIS.category,
    data: trend.map((t) => t.label),
    axisLabel: {
      ...AXIS.category.axisLabel, interval: 0, hideOverlap: true,
      formatter: (_: string, i: number) => {
        const t = trend[i];
        if (!t) return "";
        const name = t.label.split(" ")[0];
        return i === 0 || t.jm === 1 ? `${name}
${faNum(t.jy).replace(/٬/g, "")}` : name;
      },
    },
  };
}

function vAxis(fmt: (v: number) => string, extra: object = {}) {
  return { ...AXIS.value, axisLabel: { ...AXIS.value.axisLabel, formatter: fmt }, ...extra };
}

// ---------------------------------------------------------------------------
// Trend — 12 months, stacked by channel, with the target and new customers
// ---------------------------------------------------------------------------
export function trendOption(trend: DashTrend[], channel: string, f: Fmt): EChartsOption {
  const chans = channel === "all" ? (["team", "b2b", "organizational"] as const) : null;
  const bars = chans
    ? chans.map((c) => ({
        name: CHANNEL_LABEL[c], type: "bar" as const, stack: "s", barMaxWidth: 34,
        emphasis: { focus: "series" as const },
        itemStyle: { color: grad(CHANNEL_COLOR[c], 0.55), borderRadius: c === "organizational" ? [6, 6, 0, 0] : 0 },
        data: trend.map((t) => f.toUnit(t[c])),
      }))
    : [{
        name: "فروش", type: "bar" as const, barMaxWidth: 34,
        itemStyle: { color: grad(CHANNEL_COLOR[channel] ?? seriesColor(0), 0.35), borderRadius: [6, 6, 0, 0] },
        data: trend.map((t) => f.toUnit(t.net_rial)),
      }];
  const hasTarget = trend.some((t) => t.target_rial);
  return {
    tooltip: tip({ trigger: "axis", valueFormatter: (v: any) => (typeof v === "number" && v > 1000 ? f.compact(v, true) : faNum(v)) }),
    legend: legend(),
    grid: { top: 36, right: 46, bottom: 26, left: 56 },
    xAxis: monthAxis(trend),
    yAxis: [vAxis((v) => f.compact(v)),
            vAxis((v) => faNum(v), { splitLine: { show: false }, minInterval: 1, name: "مشتری جدید",
                                     nameTextStyle: { color: mutedColor(), fontSize: 10 } })],
    series: [
      ...bars,
      ...(hasTarget ? [{
        name: "تارگت", type: "line" as const, data: trend.map((t) => (t.target_rial ? f.toUnit(t.target_rial) : null)),
        symbol: "emptyCircle", symbolSize: 6, lineStyle: { type: "dashed" as const, width: 2 },
        itemStyle: { color: "#f59e0b" },
      }] : []),
      {
        name: "مشتری جدید", type: "line" as const, yAxisIndex: 1, smooth: true,
        data: trend.map((t) => t.new_customers), symbolSize: 5,
        itemStyle: { color: "#ec4899" }, lineStyle: { width: 2 },
        areaStyle: { color: grad("#ec4899", 0) , opacity: 0.15 },
      },
    ],
  };
}

// ---------------------------------------------------------------------------
// Per کارشناس
// ---------------------------------------------------------------------------
/** Sales as a bar, the target as a wide pale bar behind it — a bullet chart. */
export function repTargetOption(reps: DashRep[], f: Fmt, showPrev: boolean, prevLabel: string): EChartsOption {
  const rows = [...reps].reverse();
  return {
    tooltip: tip({
      trigger: "axis",
      formatter: (items: any) => {
        const r = rows[items[0].dataIndex];
        return [
          `<b>${r.name}</b>`,
          `فروش: ${f.compact(f.toUnit(r.net_rial), true)}`,
          `تارگت: ${r.target_rial ? f.compact(f.toUnit(r.target_rial), true) : "—"}`,
          `تحقق: ${faPct(r.target_pct)}`,
          showPrev ? `${prevLabel}: ${f.compact(f.toUnit(r.prev_net_rial), true)}` : "",
          `<span style="opacity:.7">برای جزئیات کلیک کنید</span>`,
        ].filter(Boolean).join("<br/>");
      },
    }),
    legend: legend(),
    grid: { top: 30, right: 10, bottom: 20, left: 60, containLabel: true },
    xAxis: vAxis((v) => f.compact(v)),
    yAxis: { ...AXIS.category, data: rows.map((r) => r.name), axisLabel: { ...AXIS.category.axisLabel, width: 110, overflow: "truncate" } },
    series: [
      { name: "تارگت", type: "bar", barWidth: 18, barGap: "-100%", z: 1,
        itemStyle: { color: "rgba(245,158,11,.18)", borderColor: "#f59e0b", borderWidth: 1, borderType: "dashed", borderRadius: 4 },
        data: rows.map((r) => f.toUnit(r.target_rial)) },
      { name: "فروش", type: "bar", barWidth: 10, z: 3, cursor: "pointer",
        itemStyle: { color: gradH("#3b6fed"), borderRadius: 4 },
        label: { show: true, position: "right", fontSize: 10, color: mutedColor(),
                 formatter: (p: any) => {
                   const r = rows[p.dataIndex];
                   return r.target_pct != null ? faPct(r.target_pct) : f.compact(f.toUnit(r.net_rial));
                 } },
        data: rows.map((r) => f.toUnit(r.net_rial)) },
      ...(showPrev ? [{ name: prevLabel, type: "bar" as const, barWidth: 4, z: 2,
        itemStyle: { color: "#94a3b8", borderRadius: 2 }, data: rows.map((r) => f.toUnit(r.prev_net_rial)) }] : []),
    ],
  };
}

export interface RepMetric {
  key: keyof DashRep; label: string; kind: "money" | "count" | "pct";
  color?: string;
}

/** One or two measures per کارشناس as vertical bars; percents get a 100٪ line. */
export function repBarsOption(reps: DashRep[], metrics: RepMetric[], f: Fmt, line?: RepMetric): EChartsOption {
  const val = (r: DashRep, m: RepMetric) => {
    const v = r[m.key] as number | null;
    if (v == null) return null;
    return m.kind === "money" ? f.toUnit(v) : v;
  };
  const show = (v: number, m: RepMetric) =>
    m.kind === "money" ? f.compact(v, true) : m.kind === "pct" ? faPct(v) : faNum(v);
  const pct = metrics[0].kind === "pct";
  return {
    tooltip: tip({
      trigger: "axis",
      formatter: (items: any) => [items[0].axisValueLabel, ...items.map((it: any) => {
        const m = [...metrics, ...(line ? [line] : [])].find((x) => x.label === it.seriesName)!;
        return `${it.marker}${it.seriesName}: ${it.value == null ? "—" : show(it.value, m)}`;
      })].join("<br/>"),
    }),
    legend: metrics.length + (line ? 1 : 0) > 1 ? legend() : undefined,
    grid: { top: metrics.length + (line ? 1 : 0) > 1 ? 34 : 18, right: line ? 46 : 12, bottom: 8, left: 12, containLabel: true },
    xAxis: { ...AXIS.category, data: reps.map((r) => r.name),
             axisLabel: { ...AXIS.category.axisLabel, rotate: 35, fontSize: 10, width: 90, overflow: "truncate" } },
    yAxis: [
      vAxis((v) => (metrics[0].kind === "money" ? f.compact(v) : metrics[0].kind === "pct" ? `${FA.format(v)}٪` : faNum(v))),
      ...(line ? [vAxis((v) => (line.kind === "pct" ? `${FA.format(v)}٪` : faNum(v)), { splitLine: { show: false } })] : []),
    ],
    series: [
      ...metrics.map((m, i) => ({
        name: m.label, type: "bar" as const, barMaxWidth: 26, cursor: "pointer",
        itemStyle: { color: grad(m.color ?? seriesColor(i), 0.4), borderRadius: [6, 6, 0, 0] },
        data: reps.map((r) => val(r, m)),
        ...(pct && i === 0 ? { markLine: { silent: true, symbol: "none", data: [{ yAxis: 100 }],
          lineStyle: { color: "#f59e0b", type: "dashed" as const }, label: { formatter: "۱۰۰٪", color: "#f59e0b" } } } : {}),
      })),
      ...(line ? [{ name: line.label, type: "line" as const, yAxisIndex: 1, symbolSize: 7,
        itemStyle: { color: line.color ?? "#f43f5e" }, data: reps.map((r) => val(r, line)) }] : []),
    ],
  };
}

/** Share of volume as a half donut, the total in the middle. */
export function halfDonutOption(reps: DashRep[], total: string): EChartsOption {
  const rows = reps.filter((r) => r.net_rial > 0);
  return {
    tooltip: tip({ trigger: "item", formatter: (p: any) => `<b>${p.name}</b><br/>${faPct(p.percent)}<br/><span style="opacity:.7">کلیک: جزئیات کارشناس</span>` }),
    legend: { ...legend(), top: undefined, bottom: 0, type: "scroll" },
    title: { text: total, subtext: "کل فروش", left: "center", top: "52%",
             textStyle: { fontSize: 18, fontWeight: 800, color: labelColor() },
             subtextStyle: { fontSize: 11, color: mutedColor() } },
    series: [{
      type: "pie", radius: ["58%", "100%"], center: ["50%", "78%"], startAngle: 180, endAngle: 360,
      cursor: "pointer", minAngle: 3,
      itemStyle: { borderRadius: 8, borderColor: surfaceColor(), borderWidth: 3 },
      label: { show: true, position: "outside", fontSize: 10, color: mutedColor(),
               formatter: (p: any) => (p.percent >= 4 ? `${p.name}\n${faPct(p.percent)}` : "") },
      labelLine: { length: 8, length2: 6 },
      emphasis: { scale: true, scaleSize: 10, itemStyle: { shadowBlur: 18, shadowColor: "rgba(0,0,0,.25)" } },
      animationType: "scale", animationEasing: "elasticOut",
      data: rows.map((r, i) => ({ name: r.name, value: r.net_rial, id: String(r.id), itemStyle: { color: seriesColor(i) } })),
    }],
  };
}

// ---------------------------------------------------------------------------
// Where — provinces, the map
// ---------------------------------------------------------------------------
export function provincesOption(rows: DashData["provinces"], f: Fmt): EChartsOption {
  const r = rows.filter((p) => p.name.trim() !== "تهران").slice(0, 20);
  return {
    tooltip: tip({ trigger: "axis", valueFormatter: (v: any) => f.compact(v, true) }),
    legend: legend(),
    grid: { top: 34, right: 12, bottom: 8, left: 12, containLabel: true },
    xAxis: { ...AXIS.category, data: r.map((p) => p.name), axisLabel: { ...AXIS.category.axisLabel, rotate: 40, fontSize: 10 } },
    yAxis: vAxis((v) => f.compact(v)),
    series: [
      { name: "فروش", type: "bar", barMaxWidth: 22, itemStyle: { color: grad("#0ea5e9", 0.35), borderRadius: [6, 6, 0, 0] },
        data: r.map((p) => f.toUnit(p.net_rial)) },
      { name: "تارگت", type: "bar", barMaxWidth: 22, itemStyle: { color: "rgba(245,158,11,.45)", borderRadius: [6, 6, 0, 0] },
        data: r.map((p) => f.toUnit(p.target_rial)) },
    ],
  };
}

export function gaugeOption(value: number | null, label: string): EChartsOption {
  const v = value ?? 0;
  const color = v >= 100 ? "#10b981" : v >= 70 ? "#f59e0b" : "#ef4444";
  return {
    series: [{
      type: "gauge", startAngle: 200, endAngle: -20, min: 0, max: Math.max(120, Math.ceil(v / 10) * 10),
      progress: { show: true, width: 16, roundCap: true, itemStyle: { color } },
      axisLine: { lineStyle: { width: 16, color: [[1, "rgba(148,163,184,.2)"]] }, roundCap: true },
      axisTick: { show: false }, splitLine: { show: false }, axisLabel: { show: false }, pointer: { show: false },
      anchor: { show: false },
      title: { offsetCenter: [0, "38%"], fontSize: 12, color: mutedColor() },
      detail: { offsetCenter: [0, "0%"], fontSize: 28, fontWeight: 800, color, formatter: () => (value == null ? "—" : faPct(value)) },
      data: [{ value: v, name: label }],
    }],
  };
}

export function mapOption(map: string, rows: DashData["provinces"], f: Fmt): EChartsOption {
  const data = rows.map((p) => ({ name: p.name, value: f.toUnit(p.net_rial) }));
  const byName = new Map(rows.map((p) => [p.name, p]));
  const max = Math.max(1, ...data.filter((d) => d.name.trim() !== "تهران").map((d) => d.value));
  return {
    tooltip: tip({ trigger: "item", formatter: (p: any) => {
      const r = byName.get(p.name);
      return r
        ? `<b>${p.name}</b><br/>فروش: ${f.compact(f.toUnit(r.net_rial), true)}<br/>مشتری: ${faNum(r.customers)} · فاکتور: ${faNum(r.invoices)}<br/><span style="opacity:.7">کلیک: فقط همین استان</span>`
        : `${p.name}: فروشی ندارد`;
    } }),
    visualMap: { min: 0, max, calculable: true, orient: "horizontal", left: "center", bottom: 0, itemHeight: 120, itemWidth: 10,
                 text: ["بیشتر", "کمتر"], textStyle: { color: mutedColor(), fontSize: 10 },
                 inRange: { color: ["#e0ecff", "#93b4fb", "#3b6fed", "#1e3a8a"] } },
    series: [{ type: "map", map, roam: false, layoutCenter: ["50%", "46%"], layoutSize: "95%",
               itemStyle: { borderColor: surfaceColor(), borderWidth: 1, areaColor: "rgba(148,163,184,.18)" },
               emphasis: { label: { show: true, fontSize: 11 }, itemStyle: { areaColor: "#f59e0b" } },
               label: { show: false }, data }],
  };
}

// ---------------------------------------------------------------------------
// What — products
// ---------------------------------------------------------------------------
export function treemapOption(products: DashData["products"], f: Fmt): EChartsOption {
  const cats = new Map<string, { name: string; value: number; children: any[] }>();
  for (const p of products) {
    const c = cats.get(p.category) ?? { name: p.category, value: 0, children: [] };
    c.value += f.toUnit(p.net_rial);
    c.children.push({ name: p.name, value: f.toUnit(p.net_rial), qty: p.quantity, unit: p.unit });
    cats.set(p.category, c);
  }
  const data = [...cats.values()].sort((a, b) => b.value - a.value)
    .map((c, i) => ({ ...c, itemStyle: { color: seriesColor(i) } }));
  return {
    tooltip: tip({ formatter: (p: any) => {
      const d = p.data;
      return `<b>${p.name}</b><br/>${f.compact(p.value, true)}${d?.qty ? `<br/>${faNum(d.qty)} ${d.unit}` : ""}`;
    } }),
    series: [{
      type: "treemap", roam: false, nodeClick: false, width: "100%", height: "100%", top: 0,
      breadcrumb: { show: false },
      label: { show: true, formatter: "{b}", fontSize: 11, overflow: "truncate" },
      upperLabel: { show: true, height: 22, color: "#fff", fontWeight: "bold" },
      itemStyle: { borderColor: surfaceColor(), borderWidth: 2, gapWidth: 2, borderRadius: 6 },
      levels: [
        { itemStyle: { borderWidth: 0, gapWidth: 4 } },
        { itemStyle: { gapWidth: 2 }, colorSaturation: [0.35, 0.6] },
        { colorSaturation: [0.35, 0.55], itemStyle: { borderColorSaturation: 0.6 } },
      ],
      data,
    }],
  };
}

// ---------------------------------------------------------------------------
// Who — customers
// ---------------------------------------------------------------------------
export function topCustomersOption(rows: DashData["top_customers"], f: Fmt): EChartsOption {
  const r = [...rows].reverse();
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const c = r[it[0].dataIndex];
      return `<b>${c.name}</b><br/>${f.compact(f.toUnit(c.net_rial), true)} · ${faPct(c.share_pct)} از کل<br/>${faNum(c.invoices)} فاکتور`;
    } }),
    grid: { top: 6, right: 40, bottom: 4, left: 8, containLabel: true },
    xAxis: { ...vAxis((v) => f.compact(v)), show: false },
    yAxis: { ...AXIS.category, data: r.map((c) => c.name), axisLabel: { ...AXIS.category.axisLabel, width: 150, overflow: "truncate", fontSize: 10 } },
    series: [{ type: "bar", barWidth: 12, cursor: "pointer",
      itemStyle: { color: gradH("#14b8a6"), borderRadius: 6 },
      label: { show: true, position: "right", fontSize: 10, color: mutedColor(), formatter: (p: any) => faPct(r[p.dataIndex].share_pct) },
      data: r.map((c) => f.toUnit(c.net_rial)) }],
  };
}

export function paretoOption(p: DashData["pareto"], f: Fmt): EChartsOption {
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const r = p.rows[it[0].dataIndex];
      return `<b>${faNum(it[0].dataIndex + 1)}. ${r.name}</b><br/>${f.compact(f.toUnit(r.net_rial), true)}<br/>تجمعی: ${faPct(r.cum_pct)}`;
    } }),
    grid: { top: 16, right: 40, bottom: 20, left: 50 },
    xAxis: { ...AXIS.category, data: p.rows.map((_, i) => faNum(i + 1)), axisLabel: { ...AXIS.category.axisLabel, fontSize: 9 } },
    yAxis: [vAxis((v) => f.compact(v)), vAxis((v) => `${FA.format(v)}٪`, { max: 100, splitLine: { show: false } })],
    series: [
      { type: "bar", barMaxWidth: 14, itemStyle: { color: grad("#6366f1", 0.35), borderRadius: [4, 4, 0, 0] },
        data: p.rows.map((r) => f.toUnit(r.net_rial)) },
      { type: "line", yAxisIndex: 1, smooth: true, symbol: "none", lineStyle: { width: 2.5, color: "#f43f5e" },
        areaStyle: { color: "rgba(244,63,94,.08)" }, data: p.rows.map((r) => r.cum_pct),
        markLine: { silent: true, symbol: "none", data: [{ yAxis: 80 }], lineStyle: { color: "#f59e0b", type: "dashed" },
                    label: { formatter: "۸۰٪", color: "#f59e0b" } } },
    ],
  };
}

export function newVsRepeatOption(trend: DashTrend[]): EChartsOption {
  return {
    tooltip: tip({ trigger: "axis" }),
    legend: legend(),
    grid: { top: 34, right: 10, bottom: 22, left: 36 },
    xAxis: monthAxis(trend),
    yAxis: vAxis((v) => faNum(v)),
    series: [
      { name: "مشتری تکراری", type: "bar", stack: "c", barMaxWidth: 30, itemStyle: { color: "#3b6fed" },
        data: trend.map((t) => t.active_customers - t.new_customers) },
      { name: "مشتری جدید", type: "bar", stack: "c", barMaxWidth: 30, itemStyle: { color: "#ec4899", borderRadius: [6, 6, 0, 0] },
        data: trend.map((t) => t.new_customers) },
    ],
  };
}

// ---------------------------------------------------------------------------
// When — the days
// ---------------------------------------------------------------------------
/** A Jalali month calendar: one column per week, one row per weekday. */
export function calendarOption(daily: DashData["daily"], f: Fmt): EChartsOption {
  if (!daily.length) return {};
  // Week columns run across the whole range, Saturday-first.
  const first = daily[0].weekday;
  const cells = daily.map((d, i) => [Math.floor((i + first) / 7), d.weekday, f.toUnit(d.net_rial), d.jd, d.invoices, d.jm]);
  const weeks = Math.ceil((daily.length + first) / 7);
  const max = Math.max(1, ...cells.map((c) => c[2] as number));
  const monthStarts = daily.map((d, i) => (d.jd === 1 ? Math.floor((i + first) / 7) : -1));
  return {
    tooltip: tip({ formatter: (p: any) => {
      const [, wd, v, jd, n] = p.data;
      return `${WEEKDAYS[wd]} ${faNum(jd)}<br/>${v ? f.compact(v, true) : "بدون فروش"}${n ? ` · ${faNum(n)} فاکتور` : ""}`;
    } }),
    grid: { top: 8, right: 52, bottom: 44, left: 6 },
    xAxis: { type: "category", data: Array.from({ length: weeks }, (_, i) => i), axisLine: { show: false }, axisTick: { show: false },
             axisLabel: { show: weeks <= 16, color: mutedColor(), fontSize: 9,
                          formatter: (v: string) => (monthStarts.includes(Number(v)) ? "▼" : "") }, splitArea: { show: false } },
    yAxis: { type: "category", data: WEEKDAYS, position: "right", axisLine: { show: false }, axisTick: { show: false },
             axisLabel: { color: mutedColor(), fontSize: 10 }, inverse: true },
    // The colour reads the sales column (index 2). Left to its default, a
    // visualMap reads the *last* column — the month — and paints every day of
    // a month the same pale shade.
    visualMap: { show: true, dimension: 2, min: 0, max, calculable: false, orient: "horizontal", left: "center", bottom: 0,
                 itemWidth: 10, itemHeight: 120, text: ["بیشتر", "کمتر"], textStyle: { color: mutedColor(), fontSize: 10 },
                 inRange: { color: ["#eef2ff", "#93c5fd", "#3b82f6", "#1e3a8a"] },
                 outOfRange: { color: "rgba(148,163,184,.12)" } },
    series: [{ type: "heatmap", data: cells,
      itemStyle: { borderColor: surfaceColor(), borderWidth: 3, borderRadius: 4 },
      label: { show: weeks <= 6, fontSize: 10, fontWeight: 600,
               color: "#0f172a", textBorderColor: "rgba(255,255,255,.7)", textBorderWidth: 2,
               formatter: (p: any) => faNum(p.data[3]) },
      emphasis: { itemStyle: { borderColor: "#f59e0b", borderWidth: 2 } } }],
  };
}

export function weekdayOption(w: DashData["weekday"], f: Fmt): EChartsOption {
  const max = Math.max(...w.map((d) => d.net_rial));
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const d = w[it[0].dataIndex];
      return `${WEEKDAYS[it[0].dataIndex]}<br/>${f.compact(f.toUnit(d.net_rial), true)} · ${faNum(d.invoices)} فاکتور`;
    } }),
    grid: { top: 14, right: 10, bottom: 22, left: 46 },
    xAxis: { ...AXIS.category, data: WEEKDAYS, axisLabel: { ...AXIS.category.axisLabel, fontSize: 10 } },
    yAxis: vAxis((v) => f.compact(v)),
    series: [{ type: "bar", barMaxWidth: 30,
      data: w.map((d) => ({ value: f.toUnit(d.net_rial),
        itemStyle: { color: grad(d.net_rial === max ? "#f59e0b" : "#3b82f6", 0.3),
                     borderRadius: [6, 6, 0, 0] } })) }],
  };
}

export function dailyOption(daily: DashData["daily"], f: Fmt): EChartsOption {
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const d = daily[it[0].dataIndex];
      return `${WEEKDAYS[d.weekday]} ${faNum(d.jd)}/${faNum(d.jm)}<br/>${f.compact(f.toUnit(d.net_rial), true)} · ${faNum(d.invoices)} فاکتور`;
    } }),
    grid: { top: 14, right: 10, bottom: 22, left: 46 },
    xAxis: { ...AXIS.category, data: daily.map((d) => `${faNum(d.jd)}/${faNum(d.jm)}`), axisLabel: { ...AXIS.category.axisLabel, fontSize: 9 } },
    yAxis: vAxis((v) => f.compact(v)),
    series: [{ type: "bar", barMaxWidth: 14, itemStyle: { color: grad("#0ea5e9", 0.3), borderRadius: [4, 4, 0, 0] },
      data: daily.map((d) => f.toUnit(d.net_rial)) }],
  };
}

/** The «همه» tab: the three channels as a donut. */
export function channelDonutOption(ch: NonNullable<DashData["channels"]>, f: Fmt): EChartsOption {
  return {
    tooltip: tip({ trigger: "item", formatter: (p: any) => `<b>${p.name}</b><br/>${f.compact(f.toUnit(p.value), true)} · ${faPct(p.percent)}<br/><span style="opacity:.7">کلیک: رفتن به داشبورد کانال</span>` }),
    legend: { ...legend(), top: undefined, bottom: 0 },
    series: [{ type: "pie", radius: ["48%", "76%"], center: ["50%", "45%"], cursor: "pointer",
      itemStyle: { borderRadius: 10, borderColor: surfaceColor(), borderWidth: 3 },
      label: { formatter: (p: any) => faPct(p.percent), fontSize: 12, fontWeight: 700, color: mutedColor() },
      emphasis: { scaleSize: 8 },
      data: ch.map((c) => ({ name: c.label, value: c.net_rial, id: c.key, itemStyle: { color: CHANNEL_COLOR[c.key] } })) }],
  };
}
