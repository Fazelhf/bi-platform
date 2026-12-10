/**
 * The seasonal music: the file the CEO uploaded for the theme in تنظیمات
 * سایت, or — for Christmas with nothing uploaded — the built-in Jingle Bells.
 * The upload is fetched through the signed-in API once, kept as a blob URL,
 * and played on a loop. Only ever started from a click: browsers block sound
 * before one.
 */
import api from "@/api/client";
import { playJingle, stopJingle } from "./jingle";

export interface MusicInfo {
  name: string;
  size: number;
  updated: string;
}

let audio: HTMLAudioElement | null = null;
const cache = new Map<string, string>(); // `${theme}@${updated}` → blob URL

export async function playSeasonal(theme: string, info: MusicInfo | null | undefined) {
  stopSeasonal();
  if (!info) {
    if (theme === "xmas") playJingle();
    return;
  }
  const key = `${theme}@${info.updated}`;
  let url = cache.get(key);
  if (!url) {
    const { data } = await api.get(`/executive/site-settings/music/${theme}/`, { responseType: "blob", params: { v: info.updated } });
    url = URL.createObjectURL(data as Blob);
    cache.set(key, url);
  }
  audio = new Audio(url);
  audio.loop = true;
  audio.volume = 0.6;
  await audio.play();
}

export function stopSeasonal() {
  stopJingle();
  if (audio) {
    audio.pause();
    audio = null;
  }
}

/** Whether a theme has anything to play. */
export function hasMusic(theme: string, info: MusicInfo | null | undefined) {
  return !!info || theme === "xmas";
}
