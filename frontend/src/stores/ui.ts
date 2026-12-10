import { defineStore } from "pinia";
import { store } from "@/lib/storage";
import api from "@/api/client";
import { IOS_PALETTE, paletteByKey, type Palette } from "@/components/charts/palettes";
import { bumpChartTheme } from "@/components/charts/theme";
import type { MusicInfo } from "@/components/holiday/music";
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

/** Seasonal effect, chosen by the CEO for everyone (site setting
 *  `seasonal_theme`, cached here so the first paint already knows): off,
 *  the full Christmas dress, or just snow or rain. While one is on, each
 *  person can switch it off for themself; while it is off there is nothing
 *  to switch, and nobody sees the button. */
export type Seasonal = "off" | "xmas" | "snow" | "rain" | "yalda" | "geese";
const SEASONALS: Seasonal[] = ["off", "xmas", "snow", "rain", "yalda", "geese"];
/** Themes only managers see; everyone else gets nothing, not even the button. */
export const MANAGER_ONLY: Seasonal[] = ["geese"];
function asSeasonal(v: unknown): Seasonal {
  return SEASONALS.includes(v as Seasonal) ? (v as Seasonal) : "off";
}
function applyEffect(effect: Seasonal) {
  document.documentElement.classList.toggle("xmas", effect === "xmas");
  document.documentElement.classList.toggle("yalda", effect === "yalda");
  syncThemeColor();
}

export const useUiStore = defineStore("ui", {
  state: () => ({
    chartTheme: (store.get("chartTheme") || "modern") as string,
    dark: initialDark(),
    skin: initialSkin(),
    /** What the CEO picked for everyone. */
    seasonal: asSeasonal(store.get("seasonalSite")),
    /** This person switched the effect off on this device. */
    seasonalOff: store.get("seasonalOff") === "1",
    /** Which seasonal themes have uploaded music (names only, no bytes). */
    seasonalMusic: {} as Record<string, MusicInfo | null>,
    /** Pictures a theme uses (the head in «غازها»), names only. */
    seasonalImage: {} as Record<string, MusicInfo | null>,
    companyName: "شرکت کاغذ حساس نمابر مهر",
    /** «1.<last merged PR>» — what is live on the server, not in this bundle. */
    version: "",
    loaded: false,
  }),
  getters: {
    /** The effect this person actually sees. */
    effect(): Seasonal {
      return this.seasonalOff ? "off" : this.seasonal;
    },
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
      applyEffect(this.effect);
    },
    /** The button at the bottom of the page: this device only. */
    setSeasonalOff(off: boolean) {
      this.seasonalOff = off;
      store.set("seasonalOff", off ? "1" : "0");
      this.syncEffect();
    },
    syncEffect() {
      applyEffect(this.effect);
      bumpChartTheme();
    },
    /** CEO: upload (or replace) the music of one theme. */
    async uploadSeasonalMusic(theme: Seasonal, file: File) {
      const form = new FormData();
      form.append("file", file);
      const { data } = await api.put(`/executive/site-settings/music/${theme}/`, form);
      this.seasonalMusic = data.seasonal_music;
    },
    async deleteSeasonalMusic(theme: Seasonal) {
      const { data } = await api.delete(`/executive/site-settings/music/${theme}/`);
      this.seasonalMusic = data.seasonal_music;
    },
    async uploadSeasonalImage(theme: Seasonal, file: File) {
      const form = new FormData();
      form.append("file", file);
      const { data } = await api.put(`/executive/site-settings/image/${theme}/`, form);
      this.seasonalImage = data.seasonal_image;
    },
    async deleteSeasonalImage(theme: Seasonal) {
      const { data } = await api.delete(`/executive/site-settings/image/${theme}/`);
      this.seasonalImage = data.seasonal_image;
    },
    /** CEO choice in تنظیمات سایت. */
    async setSeasonal(key: Seasonal) {
      await api.patch("/executive/site-settings/", { seasonal_theme: key });
      this.seasonal = key;
      store.set("seasonalSite", key);
      this.syncEffect();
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
        this.seasonalMusic = data.seasonal_music ?? {};
        this.seasonalImage = data.seasonal_image ?? {};
        const seasonal = asSeasonal(data.seasonal_theme);
        store.set("seasonalSite", seasonal);
        if (seasonal !== this.seasonal) {
          this.seasonal = seasonal;
          this.syncEffect();
        }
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
