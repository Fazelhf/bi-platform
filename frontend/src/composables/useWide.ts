import { onBeforeUnmount, ref } from "vue";

/** A live `matchMedia` match. */
export function useMedia(query: string) {
  const mq = window.matchMedia(query);
  const hit = ref(mq.matches);
  const on = () => (hit.value = mq.matches);
  mq.addEventListener("change", on);
  onBeforeUnmount(() => mq.removeEventListener("change", on));
  return hit;
}

/**
 * True from the `md` breakpoint up (768px). The shells' rail can be
 * collapsed to icons on a computer; on a phone the menu is a drawer and
 * must always show its labels, whatever was saved on the computer.
 */
export function useWide() {
  return useMedia("(min-width: 768px)");
}

/** A phone: below Tailwind's `sm` (640px). */
export function usePhone() {
  return useMedia("(max-width: 639px)");
}
