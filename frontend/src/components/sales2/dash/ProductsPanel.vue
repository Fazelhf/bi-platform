<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { EChartsOption } from "@/lib/echarts";
import type { DashData } from "@/api/sales2";
import { useMoney } from "@/composables/useMoney";
import { useUiStore } from "@/stores/ui";
import { seriesColor, surfaceColor, mutedColor, TOOLTIP } from "@/components/charts/theme";
import DashChart from "./DashChart.vue";
import { faNum, faPct } from "./options";

/**
 * محصولات — the groups as a donut, the products as a ranked table.
 *
 * Replaces the treemap, whose tiles carried only Arpa's product codes
 * («79 - 36 - ساده») and read as a puzzle. Here each product is a row with
 * its group, how much was sold in its own unit, the average price, how many
 * customers bought it and its share; a slice of the donut narrows the table
 * to that group. A row opens the invoices behind it.
 */
const props = defineProps<{ products: DashData["products"] }>();
const emit = defineEmits<{ (e: "inv", f: string): void }>();
const { money, toUnit, compact } = useMoney();
const ui = useUiStore();

const group = ref<string | null>(null);
watch(() => props.products, () => { if (group.value && !groups.value.some((g) => g.name === group.value)) group.value = null; });

const total = computed(() => props.products.reduce((s, p) => s + p.net_rial, 0));
const groups = computed(() => {
  const m = new Map<string, { name: string; net: number; n: number }>();
  for (const p of props.products) {
    const g = m.get(p.category) ?? { name: p.category, net: 0, n: 0 };
    g.net += p.net_rial; g.n += 1; m.set(p.category, g);
  }
  return [...m.values()].sort((a, b) => b.net - a.net).map((g, i) => ({ ...g, color: seriesColor(i) }));
});
const colorOf = computed(() => new Map(groups.value.map((g) => [g.name, g.color])));

const option = computed<EChartsOption>(() => {
  void ui.chartTheme;
  const sel = group.value;
  return {
    tooltip: { ...TOOLTIP, trigger: "item",
      formatter: (p: any) => `<b>${p.name}</b><br/>${compact(toUnit(p.value), true)} · ${faPct(Math.round(p.percent))}<br/><span style="opacity:.7">کلیک: فقط همین گروه در جدول</span>` },
    series: [{
      type: "pie", radius: ["52%", "80%"], center: ["50%", "50%"], cursor: "pointer",
      itemStyle: { borderRadius: 6, borderColor: surfaceColor(), borderWidth: 2 },
      label: { show: false }, labelLine: { show: false },
      emphasis: { scaleSize: 6 },
      data: groups.value.map((g) => ({ name: g.name, value: g.net,
        itemStyle: { color: g.color, opacity: sel && sel !== g.name ? 0.25 : 1 } })),
    }],
    graphic: [{ type: "text", left: "center", top: "middle", silent: true,
      style: { text: sel ? `${faPct(Math.round(((groups.value.find((g) => g.name === sel)?.net ?? 0) / (total.value || 1)) * 100))}\n${sel}` : `${faNum(props.products.length)}\nمحصول`,
               align: "center", fontSize: 13, fontWeight: "bold", lineHeight: 18, fill: mutedColor(), width: 110, overflow: "truncate" } }],
  };
});

const rows = computed(() => (group.value ? props.products.filter((p) => p.category === group.value) : props.products));
const shown = computed(() => rows.value.slice(0, showAll.value ? 200 : 12));
const showAll = ref(false);
const top = computed(() => Math.max(1, ...rows.value.map((p) => p.net_rial)));
const qty = (n: number) => faNum(Math.round(n));
</script>

<template>
  <section class="bg-surface rounded-card shadow-soft p-4 min-w-0">
    <header class="flex items-start justify-between gap-2 mb-2">
      <div>
        <h3 class="text-sm font-bold text-ink">محصولات</h3>
        <p class="text-[11px] text-slate-400 mt-0.5">گروه‌ها در دایره؛ روی گروه بزنید تا جدول فقط آن گروه شود، روی هر محصول بزنید تا فاکتورهایش بیاید</p>
      </div>
    </header>
    <div v-if="!products.length" class="py-10 text-center text-xs text-slate-400">فروشی ثبت نشده</div>
    <div v-else class="grid grid-cols-1 xl:grid-cols-3 gap-4">
      <!-- groups -->
      <div class="min-w-0">
        <DashChart title="" :option="option" :height="200" class="!p-0 !shadow-none"
                   @pick="(e) => (group = group === e.name ? null : e.name)" />
        <div class="mt-1 space-y-0.5">
          <button v-for="g in groups" :key="g.name"
                  class="w-full flex items-center gap-2 rounded-lg px-2 py-1 text-xs text-right transition"
                  :class="group === g.name ? 'bg-slate-100' : 'hover:bg-slate-50'"
                  @click="group = group === g.name ? null : g.name">
            <span class="w-2.5 h-2.5 rounded-sm shrink-0" :style="{ background: g.color }" />
            <span class="flex-1 truncate text-ink">{{ g.name }}</span>
            <span class="text-slate-400">{{ faPct(Math.round((g.net / (total || 1)) * 100)) }}</span>
            <span class="w-20 text-left font-semibold text-ink">{{ money(g.net) }}</span>
          </button>
        </div>
      </div>

      <!-- products -->
      <div class="xl:col-span-2 min-w-0">
        <div v-if="group" class="flex items-center gap-2 mb-2 text-xs">
          <span class="inline-flex items-center gap-1 rounded-lg bg-slate-100 px-2 py-1 text-slate-700">
            گروه: <b>{{ group }}</b>
            <button class="mr-1 text-slate-400 hover:text-red-600" @click="group = null">×</button>
          </span>
          <button class="h-7 px-2.5 rounded-lg bg-sky-50 text-sky-700 hover:bg-sky-100" @click="emit('inv', `cat:${group}`)">فاکتورهای این گروه ←</button>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-xs">
            <thead>
              <tr class="text-slate-400 border-b border-slate-100">
                <th class="text-right font-medium py-1.5 w-6">#</th>
                <th class="text-right font-medium py-1.5">محصول</th>
                <th class="text-left font-medium py-1.5">مقدار</th>
                <th class="text-left font-medium py-1.5 hidden sm:table-cell">میانگین قیمت</th>
                <th class="text-left font-medium py-1.5 hidden sm:table-cell">مشتری</th>
                <th class="text-left font-medium py-1.5 w-40">فروش</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(p, i) in shown" :key="p.category + p.name + p.unit"
                  class="border-b border-slate-50 hover:bg-sky-50/50 cursor-pointer group" @click="emit('inv', `prod:${p.name}`)">
                <td class="py-1.5 text-slate-400">{{ faNum(i + 1) }}</td>
                <td class="py-1.5">
                  <p class="font-medium text-ink group-hover:text-sky-700">{{ p.name }}</p>
                  <p class="text-[10px] text-slate-400 flex items-center gap-1">
                    <span class="w-1.5 h-1.5 rounded-full" :style="{ background: colorOf.get(p.category) }" />{{ p.category }}
                  </p>
                </td>
                <td class="py-1.5 text-left whitespace-nowrap text-ink">{{ qty(p.quantity) }} <span class="text-slate-400">{{ p.unit }}</span></td>
                <td class="py-1.5 text-left whitespace-nowrap text-slate-600 hidden sm:table-cell">{{ p.quantity ? money(p.net_rial / p.quantity) : "—" }}</td>
                <td class="py-1.5 text-left text-slate-600 hidden sm:table-cell">{{ faNum(p.customers) }}</td>
                <td class="py-1.5 text-left">
                  <p class="font-semibold text-ink whitespace-nowrap">{{ money(p.net_rial) }} <span class="text-[10px] text-slate-400 font-normal">{{ faPct(Math.round((p.net_rial / (total || 1)) * 100)) }}</span></p>
                  <div class="mt-1 h-1 rounded-full bg-slate-100"><div class="h-1 rounded-full" :style="{ width: Math.max(3, (p.net_rial / top) * 100) + '%', background: colorOf.get(p.category) }" /></div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <button v-if="rows.length > 12" class="mt-2 text-xs text-sky-700 hover:underline" @click="showAll = !showAll">
          {{ showAll ? "فقط ۱۲ محصول اول" : `نمایش همه‌ی ${faNum(rows.length)} محصول` }}
        </button>
      </div>
    </div>
  </section>
</template>
