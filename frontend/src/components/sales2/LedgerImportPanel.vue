<script setup lang="ts">
import { ref } from "vue";
import { sales2Api, type LedgerBook, type LedgerBookImportResult } from "@/api/sales2";
import { apiError } from "@/components/crm/formError";
import { toast } from "@/composables/useUi";
import { faDigits, isoToJalali } from "@/utils/jalali";

/**
 * Bringing files in.
 *
 * «بدهکاران تجاری»: one آرپا export per book (رسمی = پیشگامان, غیر رسمی =
 * رول مارکت) holding every party. Each file is read first and its totals
 * shown — rows, parties, and whether آرپا's running «مانده» agrees on every
 * row — and saved only when a person confirms. Saving replaces that book.
 *
 * «گزارش وصولی»: finance's own workbook — its newest date's «رسمی» and
 * «غیر رسمی» sheets give each party's توضیحات، بازاریاب and the hand-typed
 * مانده, kept beside the computed one so any difference shows.
 */
const emit = defineEmits<{ (e: "imported"): void }>();

const FA = new Intl.NumberFormat("fa-IR");
const fa = (v: number | string | null | undefined) => FA.format(Math.round(Number(v ?? 0)));
const bal = (v: number | string | null | undefined) => {
  const n = Math.round(Number(v ?? 0));
  return n ? `${FA.format(Math.abs(n))} ${n > 0 ? "بد" : "بس"}` : "۰";
};
const jd = (iso: string | null) => {
  const j = iso ? isoToJalali(iso) : null;
  return j ? faDigits(`${j.jy}/${String(j.jm).padStart(2, "0")}/${String(j.jd).padStart(2, "0")}`) : "—";
};

const BOOKS: { key: LedgerBook; label: string; hint: string }[] = [
  { key: "main", label: "رسمی — دفتر اصلی", hint: "فایل پیشگامان" },
  { key: "second", label: "غیر رسمی — رول مارکت", hint: "فایل رول مارکت" },
];

interface Slot {
  file: File | null;
  preview: LedgerBookImportResult | null;
  done: LedgerBookImportResult | null;
  busy: boolean;
  error: string;
}
const slots = ref<Record<LedgerBook, Slot>>({
  main: { file: null, preview: null, done: null, busy: false, error: "" },
  second: { file: null, preview: null, done: null, busy: false, error: "" },
});

async function pick(book: LedgerBook, e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  (e.target as HTMLInputElement).value = "";
  if (!file) return;
  const s = slots.value[book];
  Object.assign(s, { file, preview: null, done: null, error: "", busy: true });
  try {
    s.preview = await sales2Api.ledgerBookImport(file, book, true);
  } catch (err) {
    s.error = apiError(err);
  } finally {
    s.busy = false;
  }
}

async function save(book: LedgerBook) {
  const s = slots.value[book];
  if (!s.file || !s.preview) return;
  s.busy = true;
  s.error = "";
  try {
    s.done = await sales2Api.ledgerBookImport(s.file, book);
    toast.success(`${BOOKS.find((b) => b.key === book)?.label}: ${fa(s.done.parsed.rows)} ردیف، ${fa(s.done.accounts)} طرف حساب وارد شد`);
    emit("imported");
  } catch (err) {
    s.error = apiError(err);
  } finally {
    s.busy = false;
  }
}

const collectionsResult = ref<Awaited<ReturnType<typeof sales2Api.ledgerCollectionsImport>> | null>(null);
const collectionsBusy = ref(false);
const collectionsError = ref("");

async function importCollections(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  (e.target as HTMLInputElement).value = "";
  if (!file) return;
  collectionsBusy.value = true;
  collectionsError.value = "";
  try {
    collectionsResult.value = await sales2Api.ledgerCollectionsImport(file, "main");
    emit("imported");
  } catch (err) {
    collectionsError.value = apiError(err);
  } finally {
    collectionsBusy.value = false;
  }
}

const bookLabel = (b: LedgerBook) => (b === "main" ? "رسمی" : "غیر رسمی");
</script>

<template>
  <div class="bg-surface rounded-card shadow-soft p-4 space-y-5">
    <!-- ---- بدهکاران تجاری ---- -->
    <section class="space-y-3">
      <h3 class="font-bold text-ink text-sm">۱. بدهکاران تجاری از آرپا</h3>
      <p class="text-xs text-slate-500 leading-6">
        در هر دفتر آرپا گزارش «بدهکاران تجاری» (همه‌ی اشخاص) را خروجی اکسل بگیرید و همان فایل ‎.slk‎ را اینجا بدهید.
        ورود دوباره، کل آن دفتر را با فایل تازه جایگزین می‌کند. توضیحات و فهرست کنار گذاشته‌ها می‌ماند.
      </p>
      <div class="grid md:grid-cols-2 gap-3">
        <div v-for="b in BOOKS" :key="b.key" class="border border-slate-100 rounded-xl p-3 space-y-2">
          <div class="flex items-center gap-2">
            <span class="font-medium text-ink text-sm">{{ b.label }}</span>
            <span class="text-xs text-slate-400">{{ b.hint }}</span>
            <span class="flex-1" />
            <label class="rounded-xl px-3 py-1.5 text-sm bg-slate-100 text-slate-700 cursor-pointer">
              {{ slots[b.key].busy ? "در حال خواندن…" : slots[b.key].file ? "فایل دیگر…" : "انتخاب فایل…" }}
              <input type="file" accept=".slk,.xlsx" class="hidden" :disabled="slots[b.key].busy" @change="pick(b.key, $event)" />
            </label>
          </div>
          <p v-if="slots[b.key].file" class="text-xs text-slate-500">{{ slots[b.key].file!.name }}</p>
          <p v-if="slots[b.key].error" class="bg-red-50 text-red-600 text-xs rounded-lg px-2 py-1">{{ slots[b.key].error }}</p>
          <template v-if="slots[b.key].preview">
            <div class="text-xs text-slate-600 space-y-1">
              <p>
                {{ fa(slots[b.key].preview!.parsed.rows) }} ردیف · {{ fa(slots[b.key].preview!.parsed.parties) }} طرف حساب ·
                از {{ jd(slots[b.key].preview!.parsed.first_date) }} تا {{ jd(slots[b.key].preview!.parsed.last_date) }}
              </p>
              <p v-for="a in slots[b.key].preview!.parsed.accounts" :key="a.code">
                <span class="ltr-nums">{{ faDigits(a.code) }}</span> {{ a.name }}: {{ fa(a.parties) }} طرف حساب، مانده {{ bal(a.balance) }}
              </p>
              <p :class="slots[b.key].preview!.parsed.reconciled ? 'text-emerald-600' : 'text-red-600'">
                <template v-if="slots[b.key].preview!.parsed.reconciled">
                  ✓ مانده‌ی آرپا در همه‌ی ردیف‌ها می‌خواند: {{ bal(slots[b.key].preview!.parsed.file_balance) }}
                </template>
                <template v-else>
                  ✗ از ردیف {{ fa(slots[b.key].preview!.parsed.first_bad_row) }} جمع ردیف‌ها با «مانده»ی آرپا نمی‌خواند؛ فایل کامل نیست.
                </template>
              </p>
            </div>
            <div v-if="!slots[b.key].done" class="flex items-center gap-2">
              <button
                class="rounded-xl px-4 py-2 text-sm bg-panel text-white" :disabled="slots[b.key].busy"
                @click="save(b.key)"
              >ثبت و جایگزینی دفتر</button>
              <span v-if="slots[b.key].preview!.replaces" class="text-xs text-amber-600">
                جای {{ fa(slots[b.key].preview!.replaces) }} حساب فعلی این دفتر را می‌گیرد
              </span>
            </div>
            <p v-else class="text-xs text-emerald-600">
              ✓ ثبت شد: {{ fa(slots[b.key].done!.accounts) }} طرف حساب ({{ fa(slots[b.key].done!.created) }} تازه)،
              {{ fa(slots[b.key].done!.linked) }} به مشتری CRM وصل شد<template v-if="slots[b.key].done!.emptied">،
              {{ fa(slots[b.key].done!.emptied) }} حساب دیگر در فایل نبود و صفر شد</template>.
            </p>
          </template>
        </div>
      </div>
    </section>

    <!-- ---- گزارش وصولی ---- -->
    <section class="space-y-3 border-t border-slate-100 pt-4">
      <h3 class="font-bold text-ink text-sm">۲. گزارش وصولی حسابداری (برای مقایسه)</h3>
      <p class="text-xs text-slate-500 leading-6">
        فایل هفتگی حسابداری: از برگه‌های جدیدترین تاریخ، «رسمی» به دفتر اصلی و «غیر رسمی» به رول مارکت می‌رود.
        توضیحات و بازاریاب می‌آید و مانده‌ی حسابداری کنار مانده‌ی آرپا می‌نشیند تا اختلاف دیده شود.
      </p>
      <label class="inline-block rounded-xl px-3 py-2 text-sm bg-slate-100 text-slate-700 cursor-pointer">
        {{ collectionsBusy ? "در حال خواندن…" : "انتخاب فایل گزارش وصولی…" }}
        <input type="file" accept=".xlsx,.xlsm" class="hidden" :disabled="collectionsBusy" @change="importCollections" />
      </label>
      <p v-if="collectionsError" class="bg-red-50 text-red-600 text-xs rounded-lg px-2 py-1">{{ collectionsError }}</p>
      <div v-if="collectionsResult" class="text-sm space-y-2">
        <p class="text-ink">منتهی به {{ jd(collectionsResult.as_of) }}:</p>
        <ul class="text-xs text-slate-600 space-y-0.5">
          <li v-for="x in collectionsResult.sheets" :key="x.sheet">
            برگه‌ی «{{ faDigits(x.sheet) }}» → {{ bookLabel(x.book) }}: {{ fa(x.matched) }} ردیف پیدا شد<template v-if="x.unmatched.length">، {{ fa(x.unmatched.length) }} پیدا نشد</template>
          </li>
        </ul>
        <div v-if="collectionsResult.unmatched.length" class="max-h-56 overflow-y-auto border border-slate-100 rounded-xl">
          <table class="w-full text-xs">
            <tr class="bg-slate-50 text-slate-500"><th class="text-right px-2 py-1.5">کد</th><th class="text-right px-2">نام</th><th class="text-right px-2">مانده حسابداری</th></tr>
            <tr v-for="u in collectionsResult.unmatched" :key="u.code + u.name" class="border-t border-slate-100">
              <td class="px-2 py-1 ltr-nums">{{ faDigits(u.code) }}</td><td class="px-2">{{ u.name }}</td>
              <td class="px-2 ltr-nums">{{ u.balance === null ? "" : fa(u.balance) }}</td>
            </tr>
          </table>
        </div>
        <p v-if="collectionsResult.unmatched.length" class="text-xs text-slate-500">
          این‌ها با این کد یا نام در فایل آرپای آن دفتر نیستند.
        </p>
      </div>
    </section>
  </div>
</template>
