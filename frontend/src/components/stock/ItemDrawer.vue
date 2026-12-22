<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import Drawer from "@/components/admin/Drawer.vue";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import { errorText } from "@/api/orders";
import { cartonsText, STORES, stockApi, storeLabel, type ItemDetail, type Lot, type Store } from "@/api/stock";
import { toast } from "@/composables/useUi";
import { faDigits, todayIso } from "@/utils/jalali";
import { fa } from "@/components/orders/format";
import MovesList from "./MovesList.vue";

/** One item: its lots in each store, whose orders hold them, and its history. */
const props = defineProps<{ id: number; started: Record<Store, boolean> }>();
const emit = defineEmits<{ (e: "close"): void; (e: "changed"): void; (e: "receive", store: Store): void }>();

const it = ref<ItemDetail | null>(null);
const current = ref(props.id);
const busy = ref(false);
async function load() {
  try { it.value = await stockApi.item(current.value); } catch (e) { toast.error(errorText(e)); emit("close"); }
}
watch(() => props.id, (id) => { current.value = id; it.value = null; load(); }, { immediate: true });
defineExpose({ load });

async function run(work: () => Promise<unknown>, done: string) {
  busy.value = true;
  try {
    await work();
    toast.success(done);
    act.value = null;
    editing.value = false;
    await load();
    emit("changed");
  } catch (e) { toast.error(faDigits(errorText(e))); } finally { busy.value = false; }
}

type Action = "count" | "out" | "transfer";
const act = ref<{ lot: Lot; do: Action } | null>(null);
const f = reactive({ qty: null as number | null, reason: "", date: todayIso() });
function open(lot: Lot, action: Action) {
  act.value = act.value?.lot.id === lot.id && act.value.do === action ? null : { lot, do: action };
  Object.assign(f, { qty: null, reason: "", date: todayIso() });
}
const other = (s: Store) => STORES.find((x) => x.code !== s)!;
const DOES = computed<{ key: Action; label: string }[]>(() => [
  { key: "count", label: "شمارش" }, { key: "transfer", label: "انتقال" }, { key: "out", label: "خروج" },
]);
function send() {
  const { lot, do: action } = act.value!;
  const body = action === "count" ? { counted: f.qty, reason: f.reason }
    : action === "out" ? { qty: f.qty, reason: f.reason } : { qty: f.qty, date: f.date, note: f.reason };
  return run(() => stockApi.lot(lot.id, action, body), action === "count" ? "موجودی اصلاح شد" : "ثبت شد");
}

const editing = ref(false);
const e = reactive<Record<string, any>>({});
const any = computed(() => !!it.value && (it.value.rights.tehran || it.value.rights.factory));
function edit() {
  const i = it.value!;
  Object.assign(e, {
    width_mm: i.width_mm, length_m: i.length_m, height_mm: i.height_mm, label_rows: i.label_rows, labels_per_roll: i.labels_per_roll,
    grammage: i.grammage, paper: i.paper, design: i.design, model: i.model, core_mm: i.core_mm, name: i.name, kind: i.kind,
    min_tehran: i.min_tehran, min_factory: i.min_factory, note: i.note,
  });
  editing.value = true;
}
function saveCard() {
  const was = it.value as any;
  // Only what changed: a keeper may not touch the other store's minimum.
  const body = Object.fromEntries(Object.entries(e).filter(([k, v]) => (v === "" && was[k] === null ? null : v) !== was[k]));
  if (!Object.keys(body).length) { editing.value = false; return; }
  return run(async () => { current.value = (await stockApi.editItem(current.value, body)).id; }, "ذخیره شد");
}
</script>

<template>
  <Drawer open width="lg" :busy="busy" :title="it ? faDigits(it.title) : 'کالا'" :subtitle="it?.note" @close="emit('close')">
    <div v-if="!it" class="space-y-3"><Skeleton v-for="i in 4" :key="i" class="h-16" /></div>
    <div v-else class="space-y-6 text-sm">
      <section v-for="s in STORES" :key="s.code" class="space-y-2">
        <div class="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h3 class="font-bold text-ink">{{ s.label }}</h3>
          <span>آزاد <b class="text-ink">{{ fa(it[s.code].free) }}</b></span>
          <span v-if="it[s.code].held" class="text-slate-500">رزرو سفارش {{ fa(it[s.code].held) }} · جمع {{ fa(it[s.code].on_hand) }}</span>
          <span v-if="it[s.code].low" class="text-red-600">کمتر از حداقل</span>
          <span class="flex-1" />
          <button v-if="it.rights[s.code]" class="text-sky-700" @click="emit('receive', s.code)">+ ورود</button>
        </div>
        <p v-if="!it.lots.some((l) => l.store === s.code && (l.on_hand || l.held))" class="text-slate-400">موجودی ندارد.</p>
        <div v-for="l in it.lots.filter((l) => l.store === s.code && (l.on_hand || l.held))" :key="l.id" class="rounded-xl border border-slate-200 px-3 py-2.5 space-y-2">
          <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
            <b class="text-ink tabular-nums" :class="l.on_hand < 0 ? '!text-red-600' : ''">{{ fa(l.on_hand) }} رول</b>
            <span class="text-slate-500">{{ cartonsText(l.on_hand, l.per_carton, fa) }}</span>
            <span>{{ faDigits(l.carton_type) || "کارتن نامشخص" }}</span>
            <span v-if="l.origin" class="text-slate-500">از {{ l.origin }}</span>
            <span v-if="l.held" class="text-amber-700">{{ fa(l.held) }} رزرو</span>
            <span class="flex-1" />
            <span class="flex gap-1">
              <template v-for="d in DOES" :key="d.key">
                <button v-if="it.rights[l.store] || (d.key === 'transfer' && it.rights[other(l.store).code])" class="do"
                  :class="act?.lot.id === l.id && act.do === d.key ? 'bg-panel !text-white' : ''" @click="open(l, d.key)">{{ d.label }}</button>
              </template>
            </span>
          </div>
          <form v-if="act?.lot.id === l.id" class="flex flex-wrap items-end gap-2 bg-slate-50 rounded-lg p-2.5" @submit.prevent="send">
            <label class="lbl w-32">{{ act.do === "count" ? "الان چند رول است" : act.do === "out" ? "چند رول خارج شد" : `چند رول به ${other(l.store).short}` }}
              <input v-model.number="f.qty" type="number" inputmode="numeric" :min="act.do === 'count' ? 0 : 1" :max="act.do === 'count' ? undefined : Math.max(l.free, 0)" required class="fld" />
            </label>
            <label v-if="act.do === 'transfer'" class="lbl w-36">تاریخ<JalaliDateField v-model="f.date" :clearable="false" /></label>
            <label class="lbl flex-1 min-w-[160px]">{{ act.do === "transfer" ? "توضیح (اختیاری)" : "دلیل" }}
              <input v-model="f.reason" :required="act.do !== 'transfer'" maxlength="250" class="fld" :placeholder="act.do === 'out' ? 'نمونه، ضایعات…' : ''" />
            </label>
            <button class="bg-emerald-600 text-white rounded-lg px-4 py-2 disabled:opacity-40" :disabled="busy">ثبت</button>
          </form>
        </div>
      </section>

      <section v-if="it.holds.length" class="space-y-1">
        <h3 class="font-bold text-ink">رزرو سفارش‌ها</h3>
        <p v-for="h in it.holds" :key="h.id" class="flex flex-wrap gap-x-3 py-1">
          <b class="text-ink w-16">{{ fa(h.qty) }}</b>
          <router-link v-if="h.order.sheet" class="text-sky-700" :to="{ name: 'orders-sheet', params: { id: h.order.sheet } }">{{ faDigits(h.order.text) }}</router-link>
          <span v-else>{{ h.order.text }}</span>
          <span>{{ h.order.customer }}</span>
          <span class="text-slate-400">{{ storeLabel(h.store) }}{{ h.signed ? "" : " · منتظر امضای مدیرعامل" }}</span>
        </p>
      </section>

      <section class="space-y-3">
        <div class="flex items-center"><h3 class="font-bold text-ink">شناسنامه کالا</h3><span class="flex-1" />
          <button v-if="any && !editing" class="text-sky-700" @click="edit">ویرایش و حداقل موجودی</button></div>
        <form v-if="editing" class="grid grid-cols-2 sm:grid-cols-4 gap-3" @submit.prevent="saveCard">
          <label class="lbl">عرض<input v-model.number="e.width_mm" type="number" class="fld" /></label>
          <template v-if="it.kind === 'label'">
            <label class="lbl">ارتفاع<input v-model.number="e.height_mm" type="number" class="fld" /></label>
            <label class="lbl">ردیفه<input v-model.number="e.label_rows" type="number" class="fld" /></label>
            <label class="lbl">تعداد در رول<input v-model.number="e.labels_per_roll" type="number" class="fld" /></label>
          </template>
          <label v-else class="lbl">متراژ<input v-model.number="e.length_m" type="number" class="fld" /></label>
          <label v-if="it.kind === 'roll'" class="lbl">گرماژ<input v-model.number="e.grammage" type="number" class="fld" /></label>
          <label class="lbl">{{ it.kind === "roll" ? "برند و کد کاغذ" : "جنس" }}<input v-model="e.paper" class="fld" /></label>
          <label v-if="it.kind !== 'ribbon'" class="lbl">رنگ یا طرح<input v-model="e.design" class="fld" /></label>
          <template v-if="it.kind === 'roll'">
            <label class="lbl">دستگاه<input v-model="e.model" class="fld" /></label>
            <label class="lbl">لوله<input v-model.number="e.core_mm" type="number" class="fld" /></label>
          </template>
          <label v-if="it.rights.tehran" class="lbl">حداقل در تهران<input v-model.number="e.min_tehran" type="number" min="0" class="fld" /></label>
          <label v-if="it.rights.factory" class="lbl">حداقل در کارخانه<input v-model.number="e.min_factory" type="number" min="0" class="fld" /></label>
          <label class="lbl col-span-2">یادداشت<input v-model="e.note" maxlength="300" class="fld" /></label>
          <div class="col-span-full flex flex-wrap items-center gap-2">
            <button class="bg-panel text-white rounded-xl px-5 py-2 disabled:opacity-40" :disabled="busy">ذخیره</button>
            <button type="button" class="text-slate-500 px-3 py-2" @click="editing = false">انصراف</button>
            <span class="text-xs text-slate-400">اگر با کالای دیگری یکی شود، هر دو یک کالا می‌شوند.</span>
          </div>
        </form>
        <p v-else-if="it.min_tehran || it.min_factory" class="text-slate-500">
          حداقل موجودی: {{ [it.min_tehran && `تهران ${fa(it.min_tehran)}`, it.min_factory && `کارخانه ${fa(it.min_factory)}`].filter(Boolean).join(" · ") }}
        </p>
      </section>

      <section><h3 class="font-bold text-ink">گردش</h3><MovesList :moves="it.moves" plain /></section>
    </div>
  </Drawer>
</template>

<style scoped>
.lbl { @apply block space-y-1 text-xs text-slate-500; }
.fld { @apply block w-full bg-surface border border-slate-200 rounded-lg px-2.5 py-2 text-base lg:text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
.do { @apply rounded-lg bg-slate-100 text-ink px-3 py-1.5 text-xs; }
</style>
