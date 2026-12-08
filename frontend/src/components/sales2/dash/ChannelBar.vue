<script setup lang="ts">
import { computed } from "vue";
import type { DashData } from "@/api/sales2";
import { useMoney } from "@/composables/useMoney";
import { CHANNEL_COLOR, faPct } from "./options";
import type { Tab } from "./state";

/**
 * The channel switch: a plain tab row with an underline. Each tab carries its
 * range total in small type, so the row reads as a quick split of the sales.
 */
const props = defineProps<{ tab: Tab; all: DashData | null }>();
const emit = defineEmits<{ (e: "select", t: Tab): void }>();
const { money } = useMoney();

const tabs = computed(() => {
  const a = props.all;
  const share = (k: string) => a?.channels?.find((c) => c.key === k);
  return [
    { key: "all" as Tab, label: "همه‌ی کانال‌ها", color: "#0f172a", net: a?.kpis.net_rial ?? null, share: null as number | null },
    ...(["team", "b2b", "organizational"] as const).map((k) => ({
      key: k as Tab, label: { team: "فروش همکار", b2b: "فروش B2B", organizational: "فروش بانکی" }[k],
      color: CHANNEL_COLOR[k], net: share(k)?.net_rial ?? null, share: share(k)?.share_pct ?? null,
    })),
    { key: "today" as Tab, label: "وضعیت جاری", color: "#64748b", net: null, share: null },
  ];
});
</script>

<template>
  <nav class="flex gap-x-0.5 border-b border-slate-200 overflow-x-auto no-scrollbar">
    <button v-for="t in tabs" :key="t.key"
            class="relative shrink-0 px-3 sm:px-4 pt-2 pb-2.5 text-right whitespace-nowrap transition-colors"
            :class="[tab === t.key ? 'text-ink' : 'text-slate-500 hover:text-ink', t.key === 'today' ? 'mr-auto' : '']"
            @click="emit('select', t.key)">
      <span class="flex items-center gap-1.5 text-sm" :class="tab === t.key ? 'font-bold' : 'font-medium'">
        <span v-if="t.key !== 'all' && t.key !== 'today'" class="w-2 h-2 rounded-full" :style="{ background: t.color }" />
        {{ t.label }}
      </span>
      <span v-if="t.net != null" class="block text-[11px] text-slate-400 mt-0.5">
        {{ money(t.net) }}<template v-if="t.share != null"> · {{ faPct(Math.round(t.share)) }}</template>
      </span>
      <span class="absolute inset-x-2 -bottom-px h-0.5 rounded-full transition-all"
            :style="{ background: tab === t.key ? t.color : 'transparent' }" />
    </button>
  </nav>
</template>

<style scoped>
.no-scrollbar { scrollbar-width: none; }
.no-scrollbar::-webkit-scrollbar { display: none; }
</style>
