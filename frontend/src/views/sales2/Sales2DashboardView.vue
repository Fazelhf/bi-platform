<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { DashChannel, DashData } from "@/api/sales2";
import ChannelBar from "@/components/sales2/dash/ChannelBar.vue";
import ChannelDashboard from "@/components/sales2/dash/ChannelDashboard.vue";
import TodayPanel from "@/components/sales2/dash/TodayPanel.vue";
import ClassicDashboard from "@/components/sales2/dash/ClassicDashboard.vue";
import { fetchDash, useDashState, type Tab } from "@/components/sales2/dash/state";

/**
 * داشبورد فروش ۲ — one dashboard per sales channel, all from آرپا («فروش
 * بدون بازاریاب» counts as همکار), and today's open items. The old فروش ۱
 * dashboard's look (from آرپا too) is reachable from a small menu in the corner.
 *
 * The channel dashboard is not re-created on a channel switch: it keeps its
 * data on screen while the next channel's (usually cached) arrives.
 */
const { q, push } = useDashState();

// The tab row's figures: «همه» for the same range and province.
const all = ref<DashData | null>(null);
watch(() => [q.value.from, q.value.to, q.value.province], async () => {
  try {
    all.value = await fetchDash({ channel: "all", from: q.value.from || undefined, to: q.value.to || undefined, province: q.value.province });
  } catch { /* the tabs show no figures */ }
}, { immediate: true });

const select = (t: Tab) => push({ tab: t, rep: null, det: null, inv: null });
const channelTab = computed(() => (["today", "old"].includes(q.value.tab) ? null : (q.value.tab as DashChannel)));

// ---- the old dashboard, behind a small menu --------------------------------
const OLD = [
  { key: "team", label: "فروش همکار" }, { key: "organizational", label: "فروش بانکی" }, { key: "b2b", label: "فروش B2B" },
];
const menu = ref(false);
const oldChannel = ref("team");
function openOld(k: string) {
  oldChannel.value = k;
  menu.value = false;
  push({ tab: "old", rep: null, det: null, inv: null });
}
const closeMenu = (e: MouseEvent) => { if (!(e.target as HTMLElement).closest(".old-menu")) menu.value = false; };
onMounted(() => document.addEventListener("click", closeMenu));
onBeforeUnmount(() => document.removeEventListener("click", closeMenu));
</script>

<template>
  <div class="space-y-4">
    <div class="flex items-start justify-between gap-3">
      <div>
        <h1 class="text-xl font-extrabold text-ink">داشبورد فروش</h1>
        <p class="text-xs text-slate-400 mt-0.5">همه‌ی ارقام از فاکتورهای آرپا؛ فروش بدون بازاریاب جزو فروش همکار است. B2B و بانکی با مالیات (فقط دفتر اصلی؛ رول مارکت مالیات ندارد)، همکار بدون مالیات — مثل فروش ۱. روی هر عدد و نمودار بزنید تا جزئیاتش باز شود.</p>
      </div>
      <div class="old-menu relative shrink-0">
        <button class="text-xs text-slate-500 hover:text-ink border border-slate-200 bg-surface rounded-lg px-2.5 py-1.5"
                @click="menu = !menu">داشبورد قدیم ▾</button>
        <div v-if="menu" class="absolute left-0 mt-1 w-40 bg-surface rounded-xl shadow-lg border border-slate-100 py-1 z-30">
          <button v-for="o in OLD" :key="o.key" class="block w-full text-right text-sm px-3 py-2 hover:bg-slate-50"
                  @click="openOld(o.key)">{{ o.label }}</button>
        </div>
      </div>
    </div>

    <template v-if="q.tab === 'old'">
      <div class="flex items-center justify-between gap-2 text-xs text-slate-500 border-b border-slate-200 pb-2">
        <span>داشبورد قدیم — همان ظاهر فروش ۱، با داده‌های آرپا</span>
        <button class="text-sky-600 hover:underline" @click="select('all')">بازگشت به داشبورد جدید</button>
      </div>
      <ClassicDashboard :channel="oldChannel as 'team' | 'b2b' | 'organizational'" :title="`داشبورد فروش — ${OLD.find((o) => o.key === oldChannel)?.label}`" />
    </template>
    <template v-else>
      <ChannelBar :tab="q.tab" :all="all" @select="select" />
      <TodayPanel v-if="q.tab === 'today'" />
      <ChannelDashboard v-else-if="channelTab" :channel="channelTab" />
    </template>
  </div>
</template>
