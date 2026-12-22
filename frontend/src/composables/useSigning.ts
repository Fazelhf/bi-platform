import { computed, reactive, ref, watch, type Ref } from "vue";
import { useStockCheck } from "@/composables/useStockCheck";
import { errorText, ordersApi, type Line } from "@/api/orders";
import { confirm, toast } from "@/composables/useUi";
import { fa } from "@/components/orders/format";

export const isTehranAsk = (l: Line): boolean => l.stage === "support" && !!l.my_role;

/**
 * Ticking rows and approving them together, as in any list. Nothing starts
 * ticked; «انتخاب همه» ticks every row on screen waiting for this person.
 * A پشتیبانی row still without its انبار تهران answer may be ticked, but the
 * selection is not approved until it has one.
 */
export function useSigning(rows: Ref<Line[]>, reload: () => Promise<unknown>) {
  const on = ref(new Set<number>());
  const tehran = reactive<Record<number, number | null | "">>({});
  const busy = ref(false);

  const able = computed(() => rows.value.filter((l) => l.todo.includes("sign")));
  const answered = (l: Line) => !isTehranAsk(l) || (tehran[l.id] !== null && tehran[l.id] !== undefined && tehran[l.id] !== "");
  const picked = computed(() => able.value.filter((l) => on.value.has(l.id)));
  const unanswered = computed(() => picked.value.filter((l) => !answered(l)));

  // What انبار has of each row asked about: shown beside the question, and
  // filled in as its answer until the person says otherwise.
  const asked = computed(() => rows.value.filter((l) => !l.is_demo && (isTehranAsk(l) || l.todo.includes("supply"))));
  const stock = useStockCheck(() => ({ lines: asked.value.map((l) => l.id) }));
  const suggest = computed(() => {
    const out: Record<number, number> = {};
    const taken: Record<string, number> = {}; // two rows of one item share what there is
    for (const l of asked.value) {
      const a = stock.answers.value[l.id];
      const store = isTehranAsk(l) || l.bought ? "tehran" : "factory";
      // Something like it: that one is for a person to decide.
      if (!a?.ready || a.level === "similar" || !stock.stores.value.includes(store)) continue;
      let need = isTehranAsk(l) ? l.rolls : l.allocation.produce;
      out[l.id] = 0;
      for (const s of a.same) {
        const key = `${store}|${s.title}`;
        const n = Math.max(Math.min(need, s[store] - (taken[key] ?? 0)), 0);
        taken[key] = (taken[key] ?? 0) + n;
        out[l.id] += n;
        need -= n;
      }
    }
    return out;
  });
  watch(suggest, (s) => {
    for (const l of asked.value) if (isTehranAsk(l) && tehran[l.id] === undefined && s[l.id] !== undefined) tehran[l.id] = s[l.id];
  });

  const canPick = (l: Line) => able.value.some((x) => x.id === l.id);
  const isPicked = (l: Line) => picked.value.some((x) => x.id === l.id);

  function set(lines: Line[], tick: boolean) {
    const s = new Set(on.value);
    for (const l of lines) tick ? s.add(l.id) : s.delete(l.id);
    on.value = s;
  }

  async function approve() {
    const lines = picked.value;
    const said = `${fa(lines.length)} ردیف (${fa(lines.reduce((n, l) => n + l.rolls, 0))} رول) به نام شما تأیید می‌شود.`;
    if (!(await confirm({ title: "تأیید یکجا", message: said, okText: "تأیید" }))) return;
    await send(lines);
  }

  async function send(lines: Line[]) {
    busy.value = true;
    try {
      await ordersApi.decide(
        lines.map((l) => ({
          line: l.id, action: "approve" as const,
          allocation: isTehranAsk(l) ? { tehran: Number(tehran[l.id]) } : undefined,
        })),
      );
      toast.success(lines.length > 1 ? `${fa(lines.length)} ردیف تأیید شد` : "تأیید شد");
      set(lines, false);
      await reload();
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      busy.value = false;
    }
  }

  return reactive({ able, picked, unanswered, tehran, busy, canPick, isPicked, answered, set, approve, send, suggest, stock });
}

export type Signing = ReturnType<typeof useSigning>;
