/**
 * A wide table's own horizontal scrollbar sits under its last row, so on a
 * long list you had to go all the way down to move sideways. While that bottom
 * edge is out of sight, a copy of the scrollbar floats at the bottom of the
 * visible part and drives the table.
 *
 * App-wide, for every `.overflow-x-auto` / `.overflow-auto`. Touch screens
 * swipe the table directly and don't get one.
 */
const SELECTOR = ".overflow-x-auto:not(.no-scrollbar), .overflow-auto:not(.no-scrollbar)";
const HEIGHT = 14;

export function installStickyHScroll() {
  if (!window.matchMedia("(hover: hover) and (pointer: fine)").matches) return;

  const bars = new Map<HTMLElement, HTMLElement>();
  let frame = 0;
  const schedule = () => { frame ||= requestAnimationFrame(() => { frame = 0; update(); }); };
  const sizes = new ResizeObserver(schedule);

  function makeBar(el: HTMLElement) {
    const bar = document.createElement("div");
    bar.className = "sticky-hscroll";
    bar.setAttribute("aria-hidden", "true");
    bar.tabIndex = -1;
    bar.appendChild(document.createElement("div"));
    bar.addEventListener("scroll", () => {
      if (!bar.hidden && Math.abs(el.scrollLeft - bar.scrollLeft) > 1) el.scrollLeft = bar.scrollLeft;
    });
    document.body.appendChild(bar);
    bars.set(el, bar);
    return bar;
  }

  /** Where the visible part of `el` ends: the nearest vertical scroller, or the window. */
  function visibleBox(el: HTMLElement) {
    let top = 0, bottom = window.innerHeight;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (getComputedStyle(p).overflowY === "visible") continue;
      const r = p.getBoundingClientRect();
      top = Math.max(top, r.top);
      bottom = Math.min(bottom, r.bottom);
    }
    return { top, bottom };
  }

  function update() {
    const wanted = new Set<HTMLElement>();
    for (const el of document.querySelectorAll<HTMLElement>(SELECTOR)) {
      sizes.observe(el);
      if (el.scrollWidth - el.clientWidth < 2 || !el.querySelector("table")) continue;
      const box = el.getBoundingClientRect();
      if (box.bottom <= 0 || box.top >= window.innerHeight) continue;
      const view = visibleBox(el);
      // Its own bar is in sight, or only a sliver of the table is.
      if (box.bottom <= view.bottom + 1 || box.top > view.bottom - 80) continue;
      // Covered by a drawer or dialog: that one's tables get the bar instead.
      const y = view.bottom - HEIGHT - 4;
      const seen = [0.2, 0.5, 0.8].some((f) => el.contains(document.elementFromPoint(box.left + box.width * f, y)));
      if (!seen) continue;

      wanted.add(el);
      const bar = bars.get(el) ?? makeBar(el);
      bar.hidden = false;
      bar.style.direction = getComputedStyle(el).direction;
      bar.style.left = `${box.left}px`;
      bar.style.width = `${box.width}px`;
      bar.style.top = `${view.bottom - HEIGHT}px`;
      // Same travel as the table, whatever its borders take.
      (bar.firstElementChild as HTMLElement).style.width = `${el.scrollWidth - el.clientWidth + bar.clientWidth}px`;
      if (Math.abs(bar.scrollLeft - el.scrollLeft) > 1) bar.scrollLeft = el.scrollLeft;
    }
    for (const [el, bar] of bars) {
      if (!el.isConnected) { bar.remove(); bars.delete(el); sizes.unobserve(el); }
      else if (!wanted.has(el)) bar.hidden = true;
    }
  }

  document.addEventListener("scroll", schedule, { capture: true, passive: true });
  window.addEventListener("resize", schedule);
  // Drawers slide in; measure again once they have settled.
  document.addEventListener("animationend", schedule, true);
  document.addEventListener("transitionend", schedule, true);
  new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
}
