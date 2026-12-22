<script setup lang="ts">
import { computed } from "vue";
import { storeLabel, type Answer, type Found, type Store } from "@/api/stock";
import { faDigits } from "@/utils/jalali";
import { fa } from "./format";

/** «همین را داریم؟» in one line: the same item, else what is like it and how it differs, else none. */
const props = defineProps<{ answer?: Answer; /** Stores that keep books; the others are not spoken for. */ stores: Store[]; rolls?: number | null; /** Other rows here ask for the same rolls. */ shared?: boolean }>();

const where = (f: { tehran: number; factory: number }) =>
  props.stores.filter((s) => f[s] > 0).map((s) => `${storeLabel(s, true)} ${fa(f[s])}`).join("، ");
const total = computed(() => (props.answer ? props.answer.tehran + props.answer.factory : 0));
const short = computed(() => (props.rolls ? Math.max(props.rolls - total.value, 0) : 0));
const papers = computed(() => [...new Set((props.answer?.same ?? []).map((s) => s.paper).filter(Boolean))].slice(0, 3).join("، "));
const like = (s: Found) => faDigits(`${s.diff.join("، ")} (${where(s)})`);
</script>

<template>
  <p v-if="answer?.ready && stores.length" class="text-xs leading-6">
    <template v-if="answer.level === 'same'">
      <span class="text-emerald-700 font-medium">در انبار هست: {{ where(answer) }} رول آزاد</span>
      <span v-if="papers" class="text-slate-500"> · {{ faDigits(papers) }}</span>
      <span v-if="shared" class="text-amber-700"> · با ردیف‌های دیگر مشترک است</span>
      <span v-else-if="short" class="text-amber-700"> · {{ fa(short) }} رول کم است</span>
    </template>
    <template v-else-if="answer.level === 'similar'">
      <span class="text-amber-700 font-medium">خودش نیست؛ مشابه دارد:</span>
      <span class="text-slate-600 mr-1">{{ answer.similar.slice(0, 2).map(like).join(" · ") }}</span>
    </template>
    <span v-else class="text-slate-500">در {{ stores.length > 1 ? "انبارها" : storeLabel(stores[0]) }} موجود نیست</span>
  </p>
</template>
