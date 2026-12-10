<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useUiStore, type Seasonal } from "@/stores/ui";
import { PALETTES } from "@/components/charts/palettes";
import SeriesChart from "@/components/charts/SeriesChart.vue";

const ui = useUiStore();
const saving = ref("");

async function pick(key: string) {
  saving.value = "در حال ذخیره…";
  try {
    await ui.setTheme(key);
    saving.value = "طرح گرافیکی روی همه‌ی چارت‌های سایت اعمال شد ✓";
  } catch {
    saving.value = "خطا در ذخیره";
  }
  window.setTimeout(() => (saving.value = ""), 4000);
}

// Sample data so each theme can be previewed live.
const cats = ["برش ۱", "برش ۲", "برش ۳", "برش ۴"];
const demo = [
  { name: "واقعی", values: [372049, 399843, 373550, 120000] },
  { name: "مطلوب", values: [416000, 416000, 432000, 480000] },
];

onMounted(() => ui.fetch());

const SEASONAL_OPTIONS: { key: Seasonal; label: string; icon: string; hint: string }[] = [
  { key: "off", label: "خاموش", icon: "⏻", hint: "هیچ افکتی نیست و دکمه‌ای هم به کاربران نشان داده نمی‌شود" },
  { key: "xmas", label: "کریسمس و سال نو", icon: "🎄", hint: "مخمل قرمز، برف، ریسه، زنگوله، سورتمه و آهنگ" },
  { key: "snow", label: "بارش برف", icon: "❄️", hint: "فقط برف آرام روی همه‌ی صفحه‌ها" },
  { key: "rain", label: "بارش باران", icon: "🌧️", hint: "فقط باران روی همه‌ی صفحه‌ها" },
  { key: "yalda", label: "شب یلدا", icon: "🍉", hint: "مخمل زرشکی، انار و هندوانه، شمع، ترمه و فال حافظ" },
  { key: "geese", label: "غازها و فرگوسن", icon: "🪿", hint: "فقط مدیران (مدیر فروش تا مدیرعامل): دسته‌ی غاز V شکل با صدا و سر فرگوسن" },
];

// ---- Music per theme ----
const uploading = ref<Seasonal | null>(null);
function fmtSize(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024)).toLocaleString("fa-IR")} کیلوبایت`;
  return `${(bytes / 1024 / 1024).toLocaleString("fa-IR", { maximumFractionDigits: 1 })} مگابایت`;
}
async function onMusicFile(theme: Seasonal, e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  if (file.size > 15 * 1024 * 1024) {
    saving.value = "حداکثر حجم موزیک ۱۵ مگابایت است";
    return;
  }
  uploading.value = theme;
  try {
    await ui.uploadSeasonalMusic(theme, file);
    saving.value = `موزیک «${file.name}» ذخیره شد 🎵`;
  } catch (err: any) {
    saving.value = err?.response?.data?.detail ?? "خطا در آپلود موزیک";
  } finally {
    uploading.value = null;
  }
  window.setTimeout(() => (saving.value = ""), 4000);
}
async function removeMusic(theme: Seasonal) {
  try {
    await ui.deleteSeasonalMusic(theme);
    saving.value = "موزیک حذف شد";
  } catch {
    saving.value = "خطا در حذف موزیک";
  }
  window.setTimeout(() => (saving.value = ""), 4000);
}

// ---- Picture per theme (the head in «غازها») ----
async function onImageFile(theme: Seasonal, e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  if (file.size > 3 * 1024 * 1024) {
    saving.value = "حداکثر حجم تصویر ۳ مگابایت است";
    return;
  }
  uploading.value = theme;
  try {
    await ui.uploadSeasonalImage(theme, file);
    saving.value = `تصویر «${file.name}» ذخیره شد`;
  } catch (err: any) {
    saving.value = err?.response?.data?.detail ?? "خطا در آپلود تصویر";
  } finally {
    uploading.value = null;
  }
  window.setTimeout(() => (saving.value = ""), 4000);
}
async function removeImage(theme: Seasonal) {
  try {
    await ui.deleteSeasonalImage(theme);
    saving.value = "تصویر حذف شد";
  } catch {
    saving.value = "خطا در حذف تصویر";
  }
  window.setTimeout(() => (saving.value = ""), 4000);
}

async function pickSeasonal(key: Seasonal) {
  if (key === ui.seasonal) return;
  try {
    await ui.setSeasonal(key);
    const o = SEASONAL_OPTIONS.find((x) => x.key === key)!;
    saving.value = key === "off" ? "تم مناسبتی برای همه خاموش شد" : `«${o.label}» برای همه روشن شد ${o.icon}`;
  } catch {
    saving.value = "خطا در ذخیره";
  }
  window.setTimeout(() => (saving.value = ""), 4000);
}
</script>

<template>
  <div class="space-y-4">
    <!-- Seasonal effect for the whole company. -->
    <div class="rounded-card bg-surface shadow-soft p-4">
      <div class="font-bold text-ink">تم مناسبتی</div>
      <p class="text-xs text-slate-400 mt-0.5">
        برای <b>همه‌ی کاربران</b> روشن می‌شود. تا روشن است، هر نفر با دکمه‌ی پایین صفحه
        می‌تواند آن را برای خودش خاموش کند. وقتی «خاموش» باشد، آن دکمه هم دیده نمی‌شود.
      </p>
      <div class="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2 mt-3" role="radiogroup" aria-label="تم مناسبتی">
        <button
          v-for="o in SEASONAL_OPTIONS"
          :key="o.key"
          role="radio"
          :aria-checked="ui.seasonal === o.key"
          :title="o.hint"
          class="rounded-2xl border-2 p-3 text-right transition"
          :class="ui.seasonal === o.key ? 'border-accent-500 bg-accent-50' : 'border-slate-100 hover:border-slate-200'"
          @click="pickSeasonal(o.key)"
        >
          <div class="text-2xl leading-none">{{ o.icon }}</div>
          <div class="font-semibold text-ink text-sm mt-2">{{ o.label }}</div>
          <div class="text-[11px] text-slate-400 mt-0.5 leading-5">{{ o.hint }}</div>
        </button>
      </div>

      <!-- The head that pops up in «غازها و فرگوسن». -->
      <div class="mt-4 pt-3 border-t border-slate-100">
        <div class="font-semibold text-ink text-sm">🪿 تصویر سر در تم غازها</div>
        <p class="text-[11px] text-slate-400 mt-0.5">
          هر چند ثانیه از گوشه‌ای از صفحه بیرون می‌آید. بهتر است PNG دوربُری‌شده (پس‌زمینه‌ی شفاف) باشد؛
          JPG گرد بریده می‌شود. png، jpg، webp یا gif تا ۳ مگابایت. فقط مدیران آن را می‌بینند.
        </p>
        <div class="flex items-center gap-3 py-2 flex-wrap">
          <div class="flex-1 min-w-[10rem] text-[11px] text-slate-400 truncate">
            <template v-if="ui.seasonalImage.geese">
              {{ ui.seasonalImage.geese!.name }} · {{ fmtSize(ui.seasonalImage.geese!.size) }}
            </template>
            <template v-else>تصویری آپلود نشده — فقط غازها پرواز می‌کنند</template>
          </div>
          <label
            class="text-xs rounded-xl px-3 py-1.5 bg-slate-100 text-slate-600 hover:bg-slate-200 cursor-pointer"
            :class="{ 'opacity-50 pointer-events-none': uploading }"
          >
            {{ ui.seasonalImage.geese ? "تعویض تصویر" : "آپلود تصویر" }}
            <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" class="hidden" @change="onImageFile('geese', $event)" />
          </label>
          <button
            v-if="ui.seasonalImage.geese"
            class="text-xs rounded-xl px-3 py-1.5 text-red-500 hover:bg-red-50"
            @click="removeImage('geese')"
          >حذف</button>
        </div>
      </div>

      <!-- Music for each theme: plays when a person presses 🎵 at the bottom of the page. -->
      <div class="mt-4 pt-3 border-t border-slate-100">
        <div class="font-semibold text-ink text-sm">موزیک هر تم</div>
        <p class="text-[11px] text-slate-400 mt-0.5">
          وقتی تم روشن است، کاربر با دکمه‌ی 🎵 پایین صفحه آن را پخش می‌کند (هیچ‌وقت خودکار پخش نمی‌شود).
          mp3، m4a، ogg، wav یا webm تا ۱۵ مگابایت.
        </p>
        <div class="mt-2 divide-y divide-slate-100">
          <div
            v-for="o in SEASONAL_OPTIONS.filter((x) => x.key !== 'off')"
            :key="o.key"
            class="flex items-center gap-3 py-2 flex-wrap"
          >
            <span class="text-xl w-7 text-center">{{ o.icon }}</span>
            <div class="flex-1 min-w-[10rem]">
              <div class="text-sm text-ink">{{ o.label }}</div>
              <div class="text-[11px] text-slate-400 truncate">
                <template v-if="ui.seasonalMusic[o.key]">
                  {{ ui.seasonalMusic[o.key]!.name }} · {{ fmtSize(ui.seasonalMusic[o.key]!.size) }}
                </template>
                <template v-else-if="o.key === 'xmas'">بدون آپلود — Jingle Bells پیش‌فرض پخش می‌شود</template>
                <template v-else>موزیکی آپلود نشده</template>
              </div>
            </div>
            <label
              class="text-xs rounded-xl px-3 py-1.5 bg-slate-100 text-slate-600 hover:bg-slate-200 cursor-pointer"
              :class="{ 'opacity-50 pointer-events-none': uploading }"
            >
              {{ uploading === o.key ? "در حال آپلود…" : ui.seasonalMusic[o.key] ? "تعویض" : "آپلود موزیک" }}
              <input type="file" accept="audio/*,.mp3,.m4a,.ogg,.wav,.webm" class="hidden" @change="onMusicFile(o.key, $event)" />
            </label>
            <button
              v-if="ui.seasonalMusic[o.key]"
              class="text-xs rounded-xl px-3 py-1.5 text-red-500 hover:bg-red-50"
              @click="removeMusic(o.key)"
            >حذف</button>
          </div>
        </div>
      </div>
    </div>

    <div>
      <h2 class="text-lg font-bold text-ink">طرح گرافیکی چارت‌ها</h2>
      <p class="text-xs text-slate-400 mt-0.5">
        یکی از چهار طرح را انتخاب کنید. انتخاب شما روی <b>همه‌ی چارت‌های همه‌ی بخش‌ها</b>
        (فروش، تولید، نمای کلی) به‌صورت هماهنگ اعمال می‌شود.
      </p>
    </div>

    <p v-if="saving" class="text-sm bg-accent-50 text-accent-700 rounded-xl p-2">{{ saving }}</p>

    <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
      <div
        v-for="p in PALETTES"
        :key="p.key"
        class="rounded-card border-2 transition cursor-pointer bg-surface p-3"
        :class="ui.chartTheme === p.key ? 'border-accent-500 shadow-pop' : 'border-transparent shadow-soft hover:border-slate-200'"
        @click="pick(p.key)"
      >
        <div class="flex items-center justify-between mb-2 px-1">
          <span class="font-semibold text-ink text-sm">{{ p.label }}</span>
          <span v-if="ui.chartTheme === p.key" class="text-xs bg-accent-500 text-white rounded-full px-2 py-0.5">فعال</span>
        </div>
        <!-- Swatches -->
        <div class="flex gap-1 px-1 mb-2">
          <span v-for="c in p.series.slice(0, 6)" :key="c" class="w-6 h-6 rounded-lg" :style="{ background: c }"></span>
        </div>
        <!-- Live preview (renders with the *active* theme once selected) -->
        <SeriesChart title="پیش‌نمایش" :categories="cats" :series="demo" :height="170" />
      </div>
    </div>
  </div>
</template>
