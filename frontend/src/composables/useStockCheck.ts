import { onUnmounted, ref, watch } from "vue";
import { stockApi, type Answer, type Store } from "@/api/stock";

/**
 * «همین را داریم؟» for the rows on screen, asked again as they change.
 * Silent when it cannot answer: a store not started, or no answer at all,
 * must never look like «نداریم», nor stand in the way of an order.
 */
export function useStockCheck(ask: () => { rows: unknown[] } | { lines: number[] } | null) {
  const stores = ref<Store[]>([]);
  const answers = ref<Record<string, Answer>>({});
  let timer = 0, turn = 0;
  watch(() => JSON.stringify(ask()), (text) => {
    clearTimeout(timer);
    const mine = ++turn;
    const body = JSON.parse(text);
    if (!body || !(body.rows ?? body.lines).length) { answers.value = {}; return; }
    timer = window.setTimeout(async () => {
      const r = await stockApi.check(body).catch(() => null);
      if (mine !== turn) return;
      stores.value = r?.stores ?? [];
      answers.value = r?.rows ?? {};
    }, 350);
  }, { immediate: true });
  onUnmounted(() => { clearTimeout(timer); turn++; });
  return { stores, answers };
}
