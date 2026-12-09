<script setup lang="ts" generic="T extends { id: number }">
import { onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { useClickOutside } from "@/composables/useClickOutside";

/**
 * A text box that searches as you type and offers matches underneath.
 *
 * The text stays editable after a pick: a row's customer or product is
 * chosen from the list, but the paper form always allowed a correction in
 * the margin, so the label can still be changed by hand.
 */
const props = withDefaults(defineProps<{
  modelValue: string;
  search: (q: string) => Promise<T[]>;
  placeholder?: string;
  /** Linked to a record (shows a check) vs free text. */
  linked?: boolean;
  invalid?: boolean;
  minChars?: number;
}>(), { placeholder: "", linked: false, invalid: false, minChars: 1 });

const emit = defineEmits<{
  (e: "update:modelValue", v: string): void;
  (e: "pick", item: T): void;
  (e: "typed"): void;
}>();

const root = ref<HTMLElement | null>(null);
const open = ref(false);
const hits = shallowRef<T[]>([]);
const active = ref(0);
const loading = ref(false);
let timer: number | undefined;
let seq = 0;

useClickOutside(root, () => (open.value = false));
onBeforeUnmount(() => window.clearTimeout(timer));

function run(q: string) {
  window.clearTimeout(timer);
  if (q.trim().length < props.minChars) {
    hits.value = [];
    return;
  }
  timer = window.setTimeout(async () => {
    const mine = ++seq;
    loading.value = true;
    try {
      const got = await props.search(q);
      if (mine === seq) {
        hits.value = got;
        active.value = 0;
      }
    } finally {
      if (mine === seq) loading.value = false;
    }
  }, 180);
}

function onInput(e: Event) {
  const v = (e.target as HTMLInputElement).value;
  emit("update:modelValue", v);
  emit("typed");
  open.value = true;
  run(v);
}

function onFocus() {
  open.value = true;
  if (!hits.value.length) run(props.modelValue);
}

function choose(item: T) {
  emit("pick", item);
  open.value = false;
}

function onKey(e: KeyboardEvent) {
  if (!open.value || !hits.value.length) return;
  if (e.key === "ArrowDown") { active.value = (active.value + 1) % hits.value.length; e.preventDefault(); }
  else if (e.key === "ArrowUp") { active.value = (active.value - 1 + hits.value.length) % hits.value.length; e.preventDefault(); }
  else if (e.key === "Enter") { choose(hits.value[active.value]); e.preventDefault(); }
  else if (e.key === "Escape") open.value = false;
}

watch(() => props.modelValue, (v, old) => { if (!open.value && v !== old) hits.value = []; });
</script>

<template>
  <div ref="root" class="relative">
    <input
      :value="modelValue" :placeholder="placeholder"
      class="w-full bg-slate-100 rounded-lg px-2.5 py-1.5 text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300"
      :class="[invalid ? 'ring-2 ring-red-300' : '', linked ? 'pl-7' : '']"
      @input="onInput" @focus="onFocus" @keydown="onKey"
    />
    <span v-if="linked" class="absolute left-2 top-1/2 -translate-y-1/2 text-emerald-600 text-xs" title="از فهرست انتخاب شده">✓</span>
    <div
      v-if="open && (hits.length || loading)"
      class="absolute z-30 top-full mt-1 right-0 min-w-full w-[360px] bg-surface rounded-xl shadow-pop border border-slate-100 max-h-72 overflow-y-auto"
    >
      <p v-if="loading && !hits.length" class="px-3 py-2 text-xs text-slate-400">در حال جستجو…</p>
      <button
        v-for="(h, i) in hits" :key="h.id" type="button"
        class="block w-full text-right px-3 py-2 text-sm border-b border-slate-50 last:border-0"
        :class="i === active ? 'bg-slate-100' : 'hover:bg-slate-50'"
        @mouseenter="active = i" @mousedown.prevent="choose(h)"
      >
        <slot :item="h" />
      </button>
    </div>
  </div>
</template>
