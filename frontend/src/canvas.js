// Khung dọc 9:16. Các số và phép tính ở đây phải giống app/canvas.py; tests/test_canvas.py so hai bên với nhau.
export const W = 1080, H = 1920, SAFE = 0.88, GAP = 24, DIM = 0.5, RICH = 1.5;

/** Hình video, đã bỏ phần cắt ở trên và dưới, nằm ở đâu trong khung: [x, y, rộng, cao]. */
export function place(c, w, h) {
  h *= 1 - (c.cut_top + c.cut_bottom) / 100;
  const k = (Math.min(W / w, (0.75 * H) / h) * c.zoom) / 100, vw = w * k, vh = h * k;
  return [(W - vw) / 2, ((H - vh) * autoY(c, vh)) / 100, vw, vh];
}
const autoY = (c, vh) => c.y ?? (vh > 0.6 * H ? 100 : 50);
/** Vị trí lên xuống của hình đang dùng, kể cả khi app tự chọn. */
export const heightOf = (c, w, h) => autoY(c, place(c, w, h)[3]);

// ---------- màn hình TikTok ----------

/** Cỡ màn hình giả lập. Bản máy tính đo trên trang tiktok.com ngày 25/12/2026; bản điện thoại dựng theo máy 390x844 nên chỉ gần đúng. */
export const SCREENS = { phone: [390, 844], pc: [1440, 900] };

/** Video có tỉ lệ ratio (rộng/cao) được TikTok đặt ở đâu trên màn hình: [x, y, rộng, cao]. */
export function seat(view, ratio) {
  if (view === "phone") {
    const h = 761; // từ mép trên máy tới thanh menu dưới cùng
    if (ratio > 0.6) return [0, (h - 390 / ratio) / 2, 390, 390 / ratio]; // video ngang, vuông: thu vừa bề ngang, trên dưới để đen
    return [(390 - h * ratio) / 2, 0, h * ratio, h]; // video dọc: phủ kín chiều cao, máy dài thì lẹm một ít ở hai mép
  }
  const h = Math.min(868, 639 / ratio), w = h * ratio;
  return [264 + (735 - 64 - w) / 2, (900 - h) / 2, w, h];
}
