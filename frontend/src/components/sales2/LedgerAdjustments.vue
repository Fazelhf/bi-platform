<script setup lang="ts">
import { computed, ref } from "vue";
import { sales2Api, type LedgerDetail } from "@/api/sales2";
import JalaliDateField from "@/components/JalaliDateField.vue";
import MoneyInput from "@/components/MoneyInput.vue";
import { apiError } from "@/components/crm/formError";
import { confirm, toast } from "@/composables/useUi";
import { faDigits, isoToJalali, todayIso } from "@/utils/jalali";

/**
 * اصلاح حسابدار — finance's own correction to one party's balance, outside
 * آرپا: «this party owes this much less (or more), because …». آرپا's rows
 * stay as they are; the correction sits on top of them, from its date on,
 * with its reason, until finance changes or removes it.
 *
 * Two ways in, because finance thinks in both: an amount to take off or add,
 * or the figure the balance should be — the difference is worked out here.
 * Every add, change and removal is in «تاریخچه و بازگردانی» for 72 hours.
 */
const props = defineProps<{ detail: LedgerDetail; canManage?: boolean }>();
const emit = defineEmits<{ (e: "changed"): void }>();

const FA = new Intl.NumberFormat("fa-IR");
const fa = (v: number | string | null | undefined) => FA.format(Math.abs(Math.round(Number(v ?? 0))));
const bal = (v: number | string | null | undefined) => {
  const n = Math.round(Number(v ?? 0));
  return n ? `${FA.format(Math.abs(n))} ${n > 0 ? "بد" : "بس"}` : "۰";
};
const jd = (iso: string | null | undefined) => {
  const j = iso ? isoToJalali(iso) : null;
  return j ? faDigits(`${j.jy}/${String(j.jm).padStart(2, "0")}/${String(j.jd).padStart(2, "0")}`) : "—";
};

const list = computed(() => props.detail.adjustments);
const arpa = computed(() => Number(props.detail.arpa_balance ?? props.detail.balance));
const total = computed(() => Number(props.detail.adjustment ?? 0));
const now = computed(() => Number(props.detail.balance));

// ---- the form: a new correction, or one being changed -------------------------
const open = ref(false);
const editing = ref<number | null>(null);
/** «مبلغ» = take off / add an amount; «عدد درست» = the balance it should be. */
const how = ref<"amount" | "target">("amount");
const dir = ref<"less" | "more">("less");
const amount = ref<string>("");
const target = ref<string>("");
const targetSide = ref<"debit" | "credit">("debit");
const day = ref(todayIso());
const reason = ref("");
const saving = ref(false);
const error = ref("");

/** The balance before this correction: today's, less the one being changed. */
const base = computed(() => {
  const old = list.value.find((x) => x.id === editing.value);
  return now.value - (old ? Number(old.amount) : 0);
});
/** The signed amount the form stands for. */
const signed = computed(() => {
  if (how.value === "target") {
    if (target.value === "") return 0;
    const t = Math.abs(Number(target.value)) * (targetSide.value === "credit" ? -1 : 1);
    return t - base.value;
  }
  const a = Math.abs(Number(amount.value || 0));
  return dir.value === "less" ? -a : a;
});
const after = computed(() => base.value + signed.value);
const ready = computed(() => signed.value !== 0 && reason.value.trim() !== "" && !saving.value);

function start(id: number | null = null) {
  error.value = "";
  editing.value = id;
  const x = list.value.find((y) => y.id === id);
  how.value = "amount";
  dir.value = x && Number(x.amount) > 0 ? "more" : "less";
  amount.value = x ? String(Math.abs(Number(x.amount))) : "";
  target.value = "";
  targetSide.value = now.value < 0 ? "credit" : "debit";
  day.value = x?.date ?? todayIso();
  reason.value = x?.reason ?? "";
  open.value = true;
}

async function save() {
  if (!ready.value) return;
  saving.value = true;
  error.value = "";
  try {
    const body = { date: day.value, amount: signed.value, reason: reason.value.trim() };
    if (editing.value) await sales2Api.saveLedgerAdjustment(editing.value, body);
    else await sales2Api.addLedgerAdjustment(props.detail.account.id, body);
    toast.success(editing.value ? "اصلاح به‌روز شد" : "اصلاح ثبت شد");
    open.value = false;
    emit("changed");
  } catch (e) {
    error.value = apiError(e);
  } finally {
    saving.value = false;
  }
}

async function remove(id: number) {
  const x = list.value.find((y) => y.id === id);
  if (!x) return;
  const ok = await confirm({
    title: "حذف اصلاح",
    message: `اصلاح «${x.reason}» (${fa(x.amount)} ریال ${Number(x.amount) < 0 ? "کم" : "اضافه"}) برداشته شود؟ مانده به عدد آرپا برمی‌گردد. تا ۷۲ ساعت از «تاریخچه و بازگردانی» برمی‌گردد.`,
    danger: true,
  });
  if (!ok) return;
  try {
    await sales2Api.removeLedgerAdjustment(id);
    toast.success("اصلاح برداشته شد");
    emit("changed");
  } catch (e) {
    error.value = apiError(e);
  }
}

const SEG = "rounded-lg px-3 py-1.5 text-xs transition";
</script>

<template>
  <section class="rounded-xl border border-slate-100 p-3 space-y-3">
    <!-- آرپا ± اصلاح = مانده: where the figure on screen comes from -->
    <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
      <h3 class="text-sm font-bold text-ink ml-1">اصلاح حسابدار</h3>
      <div class="flex flex-wrap items-center gap-2 text-xs ltr-nums">
        <span class="rounded-lg bg-slate-50 px-2.5 py-1.5 text-slate-600">آرپا <b class="text-ink">{{ bal(arpa) }}</b></span>
        <template v-if="total">
          <span class="text-slate-400">{{ total < 0 ? "−" : "+" }}</span>
          <span class="rounded-lg px-2.5 py-1.5" :class="total < 0 ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'">
            اصلاح <b>{{ fa(total) }}</b>
          </span>
          <span class="text-slate-400">=</span>
          <span class="rounded-lg bg-panel text-white px-2.5 py-1.5">مانده <b>{{ bal(now) }}</b></span>
        </template>
      </div>
      <span class="flex-1" />
      <button
        v-if="canManage && !open" class="rounded-xl px-3 py-1.5 text-sm bg-sky-600 text-white hover:bg-sky-500"
        @click="start()"
      >+ اصلاح تازه</button>
    </div>

    <p v-if="!list.length && !open" class="text-xs text-slate-400">
      مانده همان عدد آرپاست.
      <template v-if="canManage">اگر عدد واقعی بیرون از آرپا فرق دارد (تخفیف، توافق، کسر، خطای ثبت…)، با «اصلاح تازه» و دلیلش ثبت کنید؛ از آن تاریخ در مانده‌ی این شخص می‌نشیند.</template>
    </p>

    <!-- The corrections in force -->
    <ul v-if="list.length" class="divide-y divide-slate-100">
      <li v-for="x in list" :key="x.id" class="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
        <span
          class="rounded-md px-2 py-0.5 text-xs font-medium ltr-nums whitespace-nowrap"
          :class="Number(x.amount) < 0 ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'"
        >{{ Number(x.amount) < 0 ? "کم شد" : "اضافه شد" }} {{ fa(x.amount) }}</span>
        <span class="text-ink flex-1 min-w-[160px]">{{ x.reason }}</span>
        <span class="text-xs text-slate-400 ltr-nums">از {{ jd(x.date) }}<template v-if="x.by"> · {{ x.by }}</template></span>
        <template v-if="canManage">
          <button class="text-xs text-slate-500 hover:text-sky-700 px-1" @click="start(x.id)">ویرایش</button>
          <button class="text-xs text-slate-400 hover:text-red-600 px-1" @click="remove(x.id)">حذف</button>
        </template>
      </li>
    </ul>

    <!-- New or changed -->
    <form v-if="open" class="rounded-xl bg-slate-50 p-3 space-y-3" @submit.prevent="save">
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex rounded-xl bg-surface p-1 shadow-sm">
          <button type="button" :class="[SEG, how === 'amount' ? 'bg-slate-100 text-ink font-medium' : 'text-slate-500']" @click="how = 'amount'">مبلغ اصلاح</button>
          <button type="button" :class="[SEG, how === 'target' ? 'bg-slate-100 text-ink font-medium' : 'text-slate-500']" @click="how = 'target'">رساندن به عدد درست</button>
        </div>
        <span class="text-xs text-slate-400">
          {{ how === "amount" ? "چقدر از بدهی این شخص کم یا به آن اضافه شود" : "مانده‌ی درست را بنویسید؛ اختلافش خودش حساب می‌شود" }}
        </span>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-[auto_1fr_auto] gap-3 items-end">
        <div v-if="how === 'amount'" class="flex rounded-xl bg-surface p-1 shadow-sm">
          <button type="button" :class="[SEG, dir === 'less' ? 'bg-emerald-600 text-white' : 'text-slate-500']" @click="dir = 'less'">کم شود</button>
          <button type="button" :class="[SEG, dir === 'more' ? 'bg-amber-500 text-white' : 'text-slate-500']" @click="dir = 'more'">زیاد شود</button>
        </div>
        <div v-else class="flex rounded-xl bg-surface p-1 shadow-sm">
          <button type="button" :class="[SEG, targetSide === 'debit' ? 'bg-slate-700 text-white' : 'text-slate-500']" @click="targetSide = 'debit'">بدهکار</button>
          <button type="button" :class="[SEG, targetSide === 'credit' ? 'bg-slate-700 text-white' : 'text-slate-500']" @click="targetSide = 'credit'">بستانکار</button>
        </div>
        <label class="text-xs text-slate-500">
          {{ how === "amount" ? "مبلغ (ریال)" : "مانده‌ی درست (ریال)" }}
          <MoneyInput
            v-if="how === 'amount'" v-model="amount" integer :signed="false"
            class="mt-1 w-full bg-surface rounded-lg px-3 py-2 text-sm text-ink outline-none ltr-nums"
          />
          <MoneyInput
            v-else v-model="target" integer :signed="false"
            class="mt-1 w-full bg-surface rounded-lg px-3 py-2 text-sm text-ink outline-none ltr-nums"
          />
        </label>
        <label class="text-xs text-slate-500">
          از تاریخ
          <JalaliDateField v-model="day" class="mt-1 w-40" />
        </label>
      </div>

      <label class="block text-xs text-slate-500">
        دلیل <span class="text-red-500">*</span>
        <input
          v-model="reason" maxlength="400" placeholder="مثلاً: تخفیف توافقی خرید عمده، طبق نامه‌ی ۱۲ آذر"
          class="mt-1 w-full bg-surface rounded-lg px-3 py-2 text-sm text-ink outline-none"
        />
      </label>

      <!-- What saving will do, before it is done -->
      <div class="flex flex-wrap items-center gap-2 text-xs ltr-nums">
        <span class="text-slate-500">نتیجه:</span>
        <span class="rounded-lg bg-surface px-2.5 py-1.5 text-slate-600">{{ bal(base) }}</span>
        <template v-if="signed">
          <span class="rounded-lg px-2.5 py-1.5" :class="signed < 0 ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'">
            {{ signed < 0 ? "−" : "+" }} {{ fa(signed) }}
          </span>
          <span class="text-slate-400">←</span>
          <span class="rounded-lg bg-panel text-white px-2.5 py-1.5 font-bold">{{ bal(after) }}</span>
        </template>
        <span v-else class="text-slate-400">{{ how === "target" && target !== "" ? "همین الان همین عدد است" : "مبلغ را بنویسید" }}</span>
        <span class="flex-1" />
        <button type="button" class="rounded-xl px-3 py-2 text-sm text-slate-500 hover:bg-slate-100" @click="open = false">انصراف</button>
        <button
          type="submit" class="rounded-xl px-4 py-2 text-sm bg-panel text-white disabled:opacity-40"
          :disabled="!ready" :title="!reason.trim() ? 'دلیل را بنویسید' : ''"
        >{{ saving ? "در حال ثبت…" : editing ? "ذخیره‌ی تغییر" : "ثبت اصلاح" }}</button>
      </div>
      <p v-if="error" class="bg-red-50 text-red-600 text-xs rounded-lg px-2 py-1">{{ error }}</p>
    </form>
  </section>
</template>
