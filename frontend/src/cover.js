import { clamp } from "./api";
import { shift } from "./lettering";

const live = (way, t) => t >= way[0][0] && t < way.at(-1)[0];
/** Những khung [x, y, rộng, cao] che chữ gốc của các câu ở giây t. */
export const covered = (segments, t) => segments.flatMap((s) => (s.spot?.cover || []).filter((c) => live(c[2], t)).map(([w, h, way]) => [...shift(way, t), w, h]));

/** Những khung [x, y, rộng, cao, chữ tối?] của vùng r đang che ở giây t. */
export const boxesAt = (r, t) => {
  if (r.span === "path") return (r.path || []).filter((way) => live(way, t)).map((way) => [...shift(way, t), r.w, r.h]);
  if (r.span === "fit" && r.fit) return r.fit.filter((f) => t >= f[0] && t < f[1]).map((f) => f.slice(2));
  if (r.span !== "all" && r.ranges && !r.ranges.some(([a, b]) => t >= a && t <= b)) return [];
  return [[r.x, r.y, r.w, r.h, r.dark]];
};
/** Dòng chữ gốc trong vùng r cao bằng mấy phần của hình. */
export const lineOf = (r) => (r.span === "fit" && r.fit ? r.fit.reduce((m, f) => Math.min(m, f[5]), 1) : r.h) / 1.45;
/** Giây đầu tiên mà vùng r có che. */
export const firstTime = (r) => (r.span === "path" ? r.path?.[0]?.[0][0] : r.span === "fit" ? r.fit?.[0]?.[0] : r.span !== "all" ? r.ranges?.[0]?.[0] : 0) ?? 0;

function resize([x, y, w, h], corner, dx, dy, m = 0.015) {
  if (!corner) return [clamp(x + dx, 0, 1 - w), clamp(y + dy, 0, 1 - h), w, h];
  if (corner.includes("w")) { const nx = clamp(x + dx, 0, x + w - m); w += x - nx; x = nx; } else w = clamp(w + dx, m, 1 - x);
  if (corner.includes("n")) { const ny = clamp(y + dy, 0, y + h - m); h += y - ny; y = ny; } else h = clamp(h + dy, m, 1 - y);
  return [x, y, w, h];
}
/** Kéo khung. Khung ôm từng câu, khung đi theo logo trôi thì chỗ nào cũng dời hoặc giãn cùng một lượng. */
export function moveRegion(r, corner, dx, dy) {
  if (r.span === "path") {
    const w = clamp(r.w + (corner.includes("w") ? -dx : corner ? dx : 0), 0.015, 1), h = clamp(r.h + (corner.includes("n") ? -dy : corner ? dy : 0), 0.015, 1);
    const [mx, my] = [corner.includes("w") ? r.w - w : corner ? 0 : dx, corner.includes("n") ? r.h - h : corner ? 0 : dy];
    return { ...r, w, h, path: r.path.map((way) => way.map(([t, x, y]) => [t, x + mx, y + my])) };
  }
  const [x, y, w, h] = resize([r.x, r.y, r.w, r.h], corner, dx, dy);
  const fit = r.span === "fit" && r.fit ? r.fit.map((f) => [f[0], f[1], ...resize(f.slice(2, 6), corner, dx, dy), f[6]]) : r.fit;
  return { ...r, x, y, w, h, fit };
}
