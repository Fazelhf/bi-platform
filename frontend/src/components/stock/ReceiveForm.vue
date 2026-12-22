<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import Drawer from "@/components/admin/Drawer.vue";
import JalaliDateField from "@/components/JalaliDateField.vue";
import { errorText } from "@/api/orders";
import { newKey } from "@/api/plan";
import { STORES, stockApi, type Kind, type Rights, type StockItem, type StockOptions, type Store } from "@/api/stock";
import { toast } from "@/composables/useUi";
import { faDigits, todayIso } from "@/utils/jalali";
import { fa } from "@/components/orders/format";

/** ورود کالا: what it is, how it is packed, how many. */
const props = defineProps<{ rights: Rights; options: StockOptions | null; started: Record<Store, boolean>; item?: StockItem | null; store?: Store }>();
const emit = defineEmits<{ (e: "close"): void; (e: "saved"): void }>();

const mine = STORES.filter((s) => props.rights[s.code]);
const blank = () => ({ width_mm: null, length_m: null, height_mm: null, label_rows: 1, labels_per_roll: null, grammage: null, core_mm: null, paper: "", design: "", model: "" });
const f = reactive<Record<string, any>>({
  store: (props.store && props.rights[props.store] ? props.store : mine[0]?.code) as Store,
  receipt: "receipt", kind: "roll" as Kind, ...blank(),
  carton_type: "", per_carton: null as number | null, cartons: null as number | null, loose: null as number | null,
  origin: "", date: todayIso(), note: "",
});
const busy = ref(false);
const error = ref("");
let key = newKey();

const total = computed(() => (Number(f.per_carton) || 0) * (Number(f.cartons) || 0) + (Number(f.loose) || 0));
const more = ref(false);

async function save(again: boolean) {
  error.value = "";
  busy.value = true;
  try {
    const { kind, ...rest } = f;
    await stockApi.receive({
      ...rest, kind, receipt: props.started[f.store as Store] ? f.receipt : "opening",
      ...(props.item ? { item: props.item.id } : {}), client_key: key,
    });
    toast.success(`${fa(total.value)} رول ثبت شد`);
    key = newKey();
    emit("saved");
    if (!again) return emit("close");
    // The next lot is usually the same roll in another carton.
    Object.assign(f, { cartons: null, loose: null, note: "" });
  } catch (e) {
    error.value = faDigits(errorText(e));
  } finally {
    busy.value = false;
  }
}
function setKind(k: Kind) { Object.assign(f, blank(), { kind: k, paper: k === "label" ? "حرارتی" : "" }); }
</script>

<template>
  <Drawer open :busy="busy" :title="started[f.store as Store] ? 'ورود کالا به انبار' : 'ثبت موجودی اولیه'" :subtitle="item ? faDigits(item.title) : ''" @close="emit('close')">
    <form id="stock-receive" class="space-y-4 text-sm text-slate-600" @submit.prevent="save(false)">
      <p v-if="error" class="bg-red-50 text-red-600 rounded-xl px-3 py-2 whitespace-pre-line">{{ error }}</p>
      <datalist id="st-paper"><option v-for="v in f.kind === 'roll' ? options?.paper : options?.material[f.kind as 'label' | 'ribbon']" :key="v" :value="v" /></datalist>
      <datalist id="st-design"><option v-for="v in options?.design" :key="v" :value="v" /></datalist>
      <datalist id="st-carton"><option v-for="v in options?.carton" :key="v" :value="v" /></datalist>
      <datalist id="st-origin"><option v-for="v in options?.origin" :key="v" :value="v" /></datalist>
      <datalist id="st-gram"><option v-for="v in [48, 55, 60, 65, 70, 80]" :key="v" :value="v" /></datalist>

      <div class="flex flex-wrap gap-2">
        <div v-if="mine.length > 1" class="seg" role="group" aria-label="انبار">
          <button v-for="s in mine" :key="s.code" type="button" :aria-pressed="f.store === s.code" @click="f.store = s.code">{{ s.label }}</button>
        </div>
        <span v-else class="font-bold text-ink py-1">{{ mine[0]?.label }}</span>
        <div v-if="!item" class="seg" role="group" aria-label="نوع کالا">
          <button v-for="k in ([['roll', 'رول'], ['label', 'لیبل'], ['ribbon', 'ریبون']] as const)" :key="k[0]" type="button" :aria-pressed="f.kind === k[0]" @click="setKind(k[0])">{{ k[1] }}</button>
        </div>
      </div>

      <fieldset v-if="!item" class="grid grid-cols-2 sm:grid-cols-3 gap-3">
        <label class="lbl">عرض (میلی‌متر)<input v-model.number="f.width_mm" type="number" inputmode="numeric" min="1" required class="fld" placeholder="۷۹" /></label>
        <label v-if="f.kind !== 'label'" class="lbl">متراژ<input v-model.number="f.length_m" type="number" inputmode="numeric" min="1" required class="fld" placeholder="۳۵" /></label>
        <template v-else>
          <label class="lbl">ارتفاع (میلی‌متر)<input v-model.number="f.height_mm" type="number" inputmode="numeric" min="1" required class="fld" placeholder="۴۰" /></label>
          <label class="lbl">چند ردیفه<input v-model.number="f.label_rows" type="number" inputmode="numeric" min="1" class="fld" /></label>
          <label class="lbl">تعداد لیبل در رول<input v-model.number="f.labels_per_roll" type="number" inputmode="numeric" min="1" class="fld" placeholder="۷۵۰" /></label>
        </template>
        <label v-if="f.kind === 'roll'" class="lbl">گرماژ<input v-model.number="f.grammage" type="number" inputmode="numeric" list="st-gram" class="fld" placeholder="۴۸" /></label>
        <label class="lbl">{{ f.kind === "roll" ? "برند و کد کاغذ" : "جنس" }}<input v-model="f.paper" list="st-paper" class="fld" :placeholder="f.kind === 'roll' ? 'کانارکس 04' : ''" /></label>
        <label v-if="f.kind !== 'ribbon'" class="lbl">رنگ یا طرح چاپ<input v-model="f.design" list="st-design" class="fld" placeholder="خالی یعنی ساده" /></label>
        <template v-if="f.kind === 'roll'">
          <template v-if="more">
            <label class="lbl">دستگاه<select v-model="f.model" class="fld"><option value="">—</option><option v-for="m in options?.model" :key="m">{{ m }}</option></select></label>
            <label class="lbl">قطر لوله<input v-model.number="f.core_mm" type="number" inputmode="numeric" class="fld" /></label>
          </template>
          <button v-else type="button" class="text-sky-700 self-end text-right py-2" @click="more = true">دستگاه خودپرداز یا لوله</button>
        </template>
      </fieldset>

      <fieldset class="grid grid-cols-2 sm:grid-cols-3 gap-3 border-t border-slate-100 pt-4">
        <label class="lbl">نوع کارتن<input v-model="f.carton_type" list="st-carton" class="fld" placeholder="هانسول نمابر" /></label>
        <label class="lbl">در هر کارتن<input v-model.number="f.per_carton" type="number" inputmode="numeric" min="1" class="fld" placeholder="۷۰" /></label>
        <label class="lbl">تعداد کارتن<input v-model.number="f.cartons" type="number" inputmode="numeric" min="0" class="fld" /></label>
        <label class="lbl">رول خرد<input v-model.number="f.loose" type="number" inputmode="numeric" min="0" class="fld" placeholder="بیرون از کارتن کامل" /></label>
        <label class="lbl">دریافت از<input v-model="f.origin" list="st-origin" class="fld" placeholder="اختیاری" /></label>
        <p class="self-end pb-2">جمع: <b class="text-ink text-base">{{ fa(total) }}</b> رول</p>
      </fieldset>

      <fieldset v-if="started[f.store as Store]" class="grid grid-cols-2 sm:grid-cols-3 gap-3 border-t border-slate-100 pt-4">
        <label class="lbl">نوع ورود<select v-model="f.receipt" class="fld"><option value="receipt">رسید</option><option value="return">برگشتی مشتری</option></select></label>
        <label class="lbl">تاریخ<JalaliDateField v-model="f.date" :clearable="false" /></label>
        <label class="lbl col-span-2 sm:col-span-1">توضیح<input v-model="f.note" maxlength="250" class="fld" /></label>
      </fieldset>
    </form>
    <template #footer>
      <button class="text-sm text-slate-500 px-3 py-2" @click="emit('close')">انصراف</button>
      <button v-if="!item" class="text-sm bg-slate-100 text-ink rounded-xl px-4 py-2 disabled:opacity-40" :disabled="busy || !total" @click="save(true)">ثبت و بعدی</button>
      <button form="stock-receive" class="bg-panel text-white rounded-xl px-5 py-2 text-sm disabled:opacity-40" :disabled="busy || !total">ثبت</button>
    </template>
  </Drawer>
</template>

<style scoped>
.lbl { @apply block space-y-1 text-xs; }
.fld { @apply block w-full bg-slate-100 rounded-xl px-3 py-2 text-base lg:text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
.seg { @apply flex bg-slate-100 rounded-xl p-1; }
.seg button { @apply px-3 py-1 rounded-lg text-slate-500; }
.seg button[aria-pressed="true"] { @apply bg-surface text-ink font-bold shadow-soft; }
</style>
