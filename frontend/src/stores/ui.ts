import { defineStore } from "pinia";
import { store } from "@/lib/storage";
import api from "@/api/client";
import { IOS_PALETTE, paletteByKey, type Palette } from "@/components/charts/palettes";
import { bumpChartTheme } from "@/components/charts/theme";
import { DEFAULT_SKIN, RETIRED_SKINS, isSkinKey, type SkinKey } from "@/lib/skins";

/**
 * Site-wide UI preferences. The chart theme is chosen by the CEO in
 * تنظیمات سایت and applied to every chart across every section.
 */
/** Dark mode is a per-device preference: it lives in localStorage, not on the
 *  server, so the same account can be light on the desktop and dark at night.
 *  The default stays the light theme — dark is opt-in, never inherited from
 *  the OS, so the site looks the way it does today until someone asks for it. */
function initialDark(): boolean {
  return store.get("darkMode") === "1";
}

function applyDark(on: boolean) {
  document.documentElement.classList.toggle("dark", on);
  syncThemeColor();
}

/** The phone's status bar and the browser chrome take their colour from
 *  <meta name="theme-color">. Matching it to the page background is what
 *  makes an installed app feel native — most of all in the iOS skin, whose
 *  grouped grey (or true black) runs edge to edge. */
function syncThemeColor() {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (!meta) return;
  const rgb = getComputedStyle(document.documentElement)
    .getPropertyValue("--c-canvas")
    .trim();
  if (rgb) meta.setAttribute("content", `rgb(${rgb.replace(/\s+/g, ",")})`);
}

/** The skin is a personal choice, so it follows dark mode's rules: stored
 *  per device in localStorage, never on the server, never inherited from a
 *  colleague. With no choice made, a phone opens in iOS — the layout built
 *  for it (tab bar, sheets, cards instead of wide tables) — and anything
 *  larger in کلاسیک. The default is not stored, so it is only ever a
 *  default: the first pick in «ظاهر سایت» is saved and wins from then on. */
const PHONE = "(max-width: 767px), (pointer: coarse) and (max-width: 932px)";

function initialSkin(): SkinKey {
  const saved = store.get("skin");
  // Someone who picked a skin that has since been retired keeps the look
  // that replaced it, rather than being dropped back to کلاسیک.
  if (saved && RETIRED_SKINS[saved]) {
    store.set("skin", RETIRED_SKINS[saved]);
    return RETIRED_SKINS[saved];
  }
  if (isSkinKey(saved)) return saved;
  return window.matchMedia?.(PHONE).matches ? "ios" : DEFAULT_SKIN;
}

function applySkin(key: SkinKey) {
  document.documentElement.dataset.skin = key;
  syncThemeColor();
}

/** Christmas / New Year dress: velvet, snow, the sleigh. Off by default.
 *  The CEO can turn it on for everyone (site setting `xmas_theme`, cached
 *  here so the first paint already knows); a person's own ❄ button wins
 *  over that on their device. */
function initialXmas(): boolean {
  const mine = store.get("xmas");
  if (mine === "0" || mine === "1") return mine === "1";
  return store.get("xmasSite") === "1";
}
function applyXmas(on: boolean) {
  document.documentElement.classList.toggle("xmas", on);
  syncThemeColor();
}

export const useUiStore = defineStore("ui", {
  state: () => ({
    chartTheme: (store.get("chartTheme") || "modern") as string,
    dark: initialDark(),
    skin: initialSkin(),
    xmas: initialXmas(),
    xmasSite: store.get("xmasSite") === "1",
    companyName: "شرکت کاغذ حساس نمابر مهر",
    /** «1.<last merged PR>» — what is live on the server, not in this bundle. */
    version: "",
    loaded: false,
  }),
  getters: {
    palette(): Palette {
      return this.skin === "ios" ? IOS_PALETTE : paletteByKey(this.chartTheme);
    },
  },
  actions: {
    /** Called once at startup so the class and attribute match the stored
     *  preferences. Both run before mount — the page must never flash the
     *  wrong skin or the wrong mode. */
    initAppearance() {
      applyDark(this.dark);
      applySkin(this.skin);
      applyXmas(this.xmas);
    },
    /** The ❄ button: this device only. */
    setXmas(on: boolean) {
      store.set("xmas", on ? "1" : "0");
      this.applyXmasState(on);
    },
    applyXmasState(on: boolean) {
      if (on === this.xmas) return;
      this.xmas = on;
      applyXmas(on);
      bumpChartTheme();
    },
    /** CEO switch in تنظیمات سایت: on or off for everyone without a choice of their own. */
    async setXmasSite(on: boolean) {
      this.xmasSite = on;
      store.set("xmasSite", on ? "1" : "0");
      await api.patch("/executive/site-settings/", { xmas_theme: on });
      if (store.get("xmas") === null) this.applyXmasState(on);
    },
    toggleDark() {
      this.dark = !this.dark;
      store.set("darkMode", this.dark ? "1" : "0");
      applyDark(this.dark);
      bumpChartTheme(); // charts re-read their axis/tooltip colours
    },
    setDark(on: boolean) {
      if (on !== this.dark) this.toggleDark();
    },
    setSkin(key: SkinKey) {
      this.skin = key;
      store.set("skin", key);
      applySkin(key);
      // Charts read --c-chart-surface and the slate ramp, both of which the
      // skin rewrites, so they have to rebuild the same way they do on a
      // light/dark flip.
      bumpChartTheme();
    },
    async fetch() {
      try {
        const { data } = await api.get("/executive/site-settings/");
        this.chartTheme = data.chart_theme;
        this.companyName = data.company_name;
        this.version = data.version ?? "";
        store.set("chartTheme", data.chart_theme);
        this.xmasSite = !!data.xmas_theme;
        store.set("xmasSite", this.xmasSite ? "1" : "0");
        if (store.get("xmas") === null) this.applyXmasState(this.xmasSite);
      } catch {
        /* not signed in yet — keep the cached value */
      } finally {
        this.loaded = true;
      }
    },
    async setTheme(key: string) {
      this.chartTheme = key;
      store.set("chartTheme", key);
      await api.patch("/executive/site-settings/", { chart_theme: key });
    },
  },
});
