<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from "vue";
import { useRouter } from "vue-router";
import { errorText, ordersApi, type Line } from "@/api/orders";
import { prompt, toast } from "@/composables/useUi";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import LineWork from "./LineWork.vue";
import StageSteps from "./StageSteps.vue";
import { fa, factoryAnswer, facts, sheetLabel, itemTitle, specRest, statusText, statusTone } from "./format";

/**
 * One row beside the list: to read, not to edit — the form's fields, where
 * each part is with its button, and the full trail of who did what.
 */
const props = defineProps<{ line: Line }>();
const emit = defineEmits<{ (e: "close"): void; (e: "changed"): void }>();
const router = useRouter();
const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") emit("close"); };
onMounted(() => window.addEventListener("keydown", onKey));
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));

async function cancelLine() {
  const note = await prompt({ title: `لغو ردیف ${fa(props.line.row)}`, message: "دلیل لغو:" });
  if (note === null) return;
  try {
    await ordersApi.cancelLine(props.line.id, note);
    toast.success("ردیف لغو شد");
    emit("changed");
  } catch (e) {
    toast.error(errorText(e));
  }
}

/** مدیر سامانه: back to an earlier signature. */
async function sendBack(e: Event) {
  const el = e.target as HTMLSelectElement;
  const to = props.line.back_to.find((s) => s.value === el.value);
  el.value = "";
  if (!to) return;
  const note = await prompt({ title: `برگشت ردیف ${fa(props.line.row)} به ${to.label}`, message: "تأییدهای بعد از این مرحله دوباره گرفته می‌شود. توضیح (اختیاری):" });
  if (note === null) return;
  try {
    await ordersApi.sendBack(props.line.id, to.value, note);
    toast.success(`به ${to.label} برگشت`);
    emit("changed");
  } catch (err) {
    toast.error(errorText(err));
  }
}

const ROLE_WORD: Record<string, string> = { factory: "انبار کارخانه", tehran: "انبار تهران" };
const answer = computed(() => factoryAnswer(props.line));
const roleWord = (k: string) => ROLE_WORD[k] ?? (props.line.bought ? "تأمین با پشتیبانی" : "کارخانه");

const FIELD: Record<string, string> = {
  rolls: "تعداد رول", cartons: "تعداد کارتن", per_carton: "در کارتن", customer_name: "خریدار",
  width_mm: "سایز", length_m: "متراژ", grammage: "گرماژ", print_type: "نوع چاپ", settlement: "تسویه",
};
function changeText(ch: Record<string, any>): string {
  if (ch.allocation) {
    return Object.entries(ch.allocation as Record<string, number>).filter(([, v]) => v > 0)
      .map(([k, v]) => `${fa(v)} ${roleWord(k)}`).join("، ");
  }
  return Object.entries(ch).filter(([k]) => FIELD[k])
    .map(([k, [a, b]]) => `${FIELD[k]} ${typeof a === "number" ? fa(a) : a ?? "—"} ← ${typeof b === "number" ? fa(b) : b ?? "—"}`).join("، ");
}
const DOT: Record<string, string> = {
  approved: "bg-emerald-500", delivered: "bg-emerald-500", produced: "bg-emerald-500",
  released: "bg-emerald-500", held: "bg-orange-500", supplied: "bg-sky-500",
  rejected: "bg-red-500", cancelled: "bg-slate-400", revision: "bg-orange-500", planned: "bg-sky-500", voided: "bg-slate-400", shortage: "bg-orange-500",
};
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-[60] bg-black/20" dir="rtl" @click.self="emit('close')">
      <aside class="absolute inset-y-0 right-0 w-full sm:max-w-[480px] bg-surface shadow-pop flex flex-col">
        <!-- header -->
        <header class="px-5 pt-4 pb-3 border-b border-slate-100 space-y-3">
          <div class="flex items-start gap-3">
            <div class="flex-1 min-w-0">
              <p class="text-xs text-slate-400">{{ sheetLabel(line.sheet_number, line.is_demo) }} · ردیف {{ fa(line.row) }}</p>
              <p class="text-lg font-bold text-ink mt-0.5">
                {{ itemTitle(line) }}
                <span class="text-slate-400 font-normal text-base">· {{ fa(line.rolls) }} رول</span>
              </p>
              <p class="text-sm text-slate-500">{{ specRest(line) }}</p>
            </div>
            <button class="-m-2 w-10 h-10 grid place-items-center rounded-full bg-slate-100 text-slate-500 hover:text-ink text-xl leading-none" aria-label="بستن" @click="emit('close')">×</button>
          </div>
          <StageSteps :line="line" labels />
          <p class="text-sm font-medium" :class="statusTone(line)">
            {{ statusText(line) }}
          </p>
          <p v-if="answer" class="text-sm" :class="answer.tone"><span class="text-slate-400">جواب {{ answer.who }}:</span> {{ answer.text }}</p>
        </header>

        <div class="flex-1 overflow-y-auto px-5 py-4 space-y-5 text-sm">
          <LineWork :line="line" @changed="emit('changed')" />

          <dl class="grid grid-cols-[96px_1fr] gap-y-1.5">
            <dt class="text-slate-400">خریدار</dt><dd class="text-ink">{{ line.customer_name }}</dd>
            <dt class="text-slate-400">بازاریاب</dt><dd>{{ line.marketer_name || "—" }}</dd>
            <dt class="text-slate-400">ثبت‌کننده</dt><dd>{{ line.created_by_name }}</dd>
            <template v-for="x in facts(line)" :key="x.k"><dt class="text-slate-400">{{ x.k }}</dt><dd :class="x.hot ? 'text-red-600' : ''">{{ x.v }}</dd></template>
          </dl>

          <!-- trail -->
          <section v-if="line.events?.length" class="space-y-2">
            <h4 class="text-xs text-slate-400">تاریخچه</h4>
            <ol class="border-r-2 border-slate-100 pr-4 space-y-3">
              <li v-for="e in [...line.events].reverse()" :key="e.id" class="relative">
                <span class="absolute -right-[21px] top-1.5 w-2.5 h-2.5 rounded-full" :class="DOT[e.action] ?? 'bg-slate-300'" />
                <p class="text-ink">
                  {{ e.action_label }}<span v-if="e.as_role" class="text-slate-500"> · {{ e.as_role }}</span>
                </p>
                <p class="text-xs text-slate-400">{{ e.actor ? `${e.actor} · ` : "" }}{{ jalaliLabel(e.at, true) }}</p>
                <p v-if="Object.keys(e.changes || {}).length" class="text-xs text-sky-700">{{ changeText(e.changes) }}</p>
                <p v-if="e.note" class="text-xs text-slate-600">{{ faDigits(e.note) }}</p>
              </li>
            </ol>
          </section>
        </div>

        <footer class="px-5 py-3 border-t border-slate-100 flex gap-3 text-sm">
          <button class="text-sky-700" @click="router.push({ name: 'orders-sheet', params: { id: line.sheet } }); emit('close')">برگه‌ی کامل</button>
          <button v-if="line.editable" class="text-sky-700" @click="router.push({ name: 'orders-edit', params: { id: line.sheet } }); emit('close')">{{ ["draft", "revision"].includes(line.stage) ? "اصلاح و ارسال دوباره" : "ویرایش" }}</button>
          <select v-if="line.back_to.length" class="bg-slate-100 rounded-lg px-2 py-1 text-slate-600 outline-none" aria-label="برگرداندن به مرحله قبل" @change="sendBack">
            <option value="">برگرداندن به…</option>
            <option v-for="s in line.back_to" :key="s.value" :value="s.value">{{ s.label }}</option>
          </select>
          <span class="flex-1" />
          <button v-if="line.can_cancel" class="text-red-500" @click="cancelLine">لغو این ردیف</button>
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
