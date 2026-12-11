/**
 * Turn a photo or scan of a handwritten signature into a small transparent
 * PNG data-URL: trimmed to the ink, at most 480×180, paper made see-through
 * so it sits on any form. No server-side image work is needed.
 */
export function signatureFromFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    if (!file.type.startsWith("image/")) return reject(new Error("فقط فایل تصویری مجاز است."));
    const img = new Image();
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("فایل خوانده نشد."));
    reader.onload = () => { img.src = reader.result as string; };
    img.onerror = () => reject(new Error("تصویر خوانده نشد."));
    img.onload = () => {
      // Work at a bounded size first.
      const scale = Math.min(1, 1200 / Math.max(img.width, img.height));
      const w = Math.round(img.width * scale), h = Math.round(img.height * scale);
      const c = document.createElement("canvas");
      c.width = w; c.height = h;
      const ctx = c.getContext("2d")!;
      ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, w, h);
      ctx.drawImage(img, 0, 0, w, h);
      const data = ctx.getImageData(0, 0, w, h);
      const px = data.data;
      let x0 = w, y0 = h, x1 = -1, y1 = -1;
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const i = (y * w + x) * 4;
          const lum = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
          // Paper → transparent; ink keeps its colour, fading at the edges.
          const a = lum > 200 ? 0 : lum < 140 ? 255 : Math.round(((200 - lum) / 60) * 255);
          px[i + 3] = a;
          if (a > 40) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
        }
      }
      if (x1 < 0) return reject(new Error("امضایی در تصویر پیدا نشد."));
      ctx.putImageData(data, 0, 0);
      const pad = 8;
      x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad);
      x1 = Math.min(w - 1, x1 + pad); y1 = Math.min(h - 1, y1 + pad);
      const cw = x1 - x0 + 1, ch = y1 - y0 + 1;
      const k = Math.min(1, 480 / cw, 180 / ch);
      const out = document.createElement("canvas");
      out.width = Math.round(cw * k); out.height = Math.round(ch * k);
      out.getContext("2d")!.drawImage(c, x0, y0, cw, ch, 0, 0, out.width, out.height);
      resolve(out.toDataURL("image/png"));
    };
    reader.readAsDataURL(file);
  });
}
