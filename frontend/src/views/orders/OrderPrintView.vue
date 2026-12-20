<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { itemTitle, rowsText, supplyText } from "@/components/orders/format";
import { ordersApi, type Sheet } from "@/api/orders";
import { PRIVATE_CHANNEL } from "@/composables/useOrderFilter";
import { faDigits, jalaliLabel } from "@/utils/jalali";

/**
 * The paper form, printed from the system: same columns as the one that
 * used to be filled by hand, with each signer's real signature (where it is
 * on file) above their name and the date.
 */
const route = useRoute();
const sheet = ref<Sheet | null>(null);

onMounted(async () => {
  sheet.value = await ordersApi.sheet(String(route.params.id));
  setTimeout(() => window.print(), 300);
});

const label = computed(() => sheet.value?.form === "label");
const printNow = () => window.print();

const ROLES = ["مدیر فروش", "مدیر پشتیبانی", "مدیرعامل"];
const BACK_AT = ["revision", "sales", "support", "ceo"];

/** Who signed as each role, and when — per role, across the sheet's rows. */
const signatures = computed(() => ROLES.filter((r) => sheet.value?.channel !== PRIVATE_CHANNEL || r !== "مدیر فروش").map((role) => {
  const lines = (sheet.value?.lines ?? []).filter((l) => !["cancelled", "rejected"].includes(l.stage));
  const perLine = lines.map((l) => (l.events ?? []).filter((e, i, all) => e.action === "approved" && e.as_role === role
    // Not one مدیر سامانه has since taken the row back from.
    && !all.slice(i + 1).some((b) => b.changes?.back_to && BACK_AT.indexOf(b.changes.back_to) <= ROLES.indexOf(role) + 1)));
  const signed = perLine.flat().sort((a, b) => a.at.localeCompare(b.at));
  const last = signed[signed.length - 1];
  const rowsSigned = perLine.filter((x) => x.length).length;
  const image = last?.actor_id ? sheet.value?.signatures?.[String(last.actor_id)] ?? "" : "";
  return { role, name: last?.actor ?? "", at: last?.at ?? "", image, partial: rowsSigned > 0 && rowsSigned < lines.length };
}));

function supply(l: Sheet["lines"][number]): string {
  return supplyText(l);
}
const f = (v: number | string | null | undefined) => (v === null || v === undefined || v === "" ? "" : faDigits(v));
</script>

<template>
  <div v-if="sheet" class="page" dir="rtl">
    <div class="no-print bar">
      <button @click="$router.back()">بازگشت</button>
      <button @click="printNow">چاپ</button>
    </div>
    <h1>فرم سفارش خرید{{ label ? " — لیبل و ریبون" : "" }}</h1>
    <div class="head">
      <span>شماره برگه: {{ f(sheet.number) }}</span>
      <span>تاریخ سفارش: {{ jalaliLabel(sheet.submitted_at || sheet.created_at) }}</span>
      <span>کانال: {{ sheet.channel_label }}</span>
      <span>ثبت‌کننده: {{ sheet.created_by.name }}</span>
    </div>
    <table>
      <thead>
        <tr>
          <th>ردیف</th><th>اولویت</th><th>کالا</th>
          <th v-if="label">تعداد و ردیف</th><template v-else><th>سایز</th><th>متراژ</th><th>گرماژ</th></template><th>نوع کاغذ</th>
          <th>نوع چاپ</th><th>نوع کارتن</th><th>تعداد در کارتن</th><th>تعداد رول</th><th>تعداد کارتن</th>
          <th>نام خریدار</th><th>توضیحات</th><th>بازاریاب</th><th>تسویه</th><th>تأمین</th><th>وضعیت</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="l in sheet.lines" :key="l.id">
          <td>{{ f(l.row) }}</td>
          <td>{{ l.priority === "normal" ? "" : l.priority_label }}</td>
          <template v-if="label">
            <td>{{ itemTitle(l) }}</td>
            <td>{{ [rowsText(l.label_rows), l.labels_per_roll ? `${f(l.labels_per_roll)} تایی` : ""].filter(Boolean).join(" ") }}</td>
          </template>
          <template v-else><td>{{ itemTitle(l) }}</td><td>{{ f(l.width_mm) }}</td><td>{{ f(l.length_m) }}</td><td>{{ f(l.grammage) }}</td></template>
          <td>{{ l.paper_type }}</td><td>{{ [l.print_type, l.print_text].filter(Boolean).join(" · ") }}</td>
          <td>{{ l.carton_type }}</td><td>{{ f(l.per_carton) }}</td><td><b>{{ f(l.rolls) }}</b></td><td>{{ f(l.cartons) }}</td>
          <td>{{ l.customer_name }}</td><td>{{ l.note }}</td><td>{{ l.marketer_name }}</td><td>{{ l.settlement }}</td>
          <td>{{ supply(l) }}</td><td>{{ l.stage_label }}</td>
        </tr>
      </tbody>
    </table>
    <div class="signs">
      <div v-for="s in signatures" :key="s.role" class="sign">
        <p class="role">امضای {{ s.role }}</p>
        <img v-if="s.image" :src="s.image" alt="" class="sig" />
        <p v-if="s.name" class="name">{{ s.name }}</p>
        <p v-if="s.at" class="at">{{ jalaliLabel(s.at, true) }}{{ s.partial ? " (بخشی از ردیف‌ها)" : "" }}</p>
        <p v-if="!s.name" class="at">—</p>
      </div>
    </div>
    <p class="foot">تأییدها در سامانه ثبت شده و با نام و زمان امضاکننده نگهداری می‌شود.</p>
  </div>
</template>

<style scoped>
.page { max-width: 290mm; margin: 0 auto; padding: 10mm; background: #fff; color: #000; font-size: 11px; }
.bar { display: flex; gap: 8px; margin-bottom: 8px; }
.bar button { border: 1px solid #999; border-radius: 6px; padding: 4px 12px; }
h1 { text-align: center; font-size: 18px; font-weight: 800; margin-bottom: 8px; }
.head { display: flex; gap: 24px; justify-content: space-between; margin-bottom: 8px; font-size: 12px; }
table { width: 100%; border-collapse: collapse; }
th, td { border: 1px solid #333; padding: 4px 3px; text-align: center; }
thead th { background: #eee; font-weight: 700; }
.signs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin-top: 18px; }
.sign { border-top: 1px dashed #555; padding-top: 6px; min-height: 22mm; text-align: center; }
.role { font-weight: 700; }
.name { font-size: 13px; margin-top: 6px; }
.sig { display: block; margin: 4px auto 0; max-height: 16mm; max-width: 60mm; object-fit: contain; }
.at { color: #444; }
.foot { margin-top: 10px; color: #666; font-size: 10px; text-align: center; }
@media print {
  @page { size: A4 landscape; margin: 8mm; }
  .no-print { display: none !important; }
  .page { padding: 0; }
}
</style>
