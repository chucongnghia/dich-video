// Đặt chữ Việt vào đúng chỗ chữ gốc trên hình. Các số và phép tính ở đây phải giống app/lettering.py; tests/test_spots.py so hai bên với nhau.
export const LEAD = 1.2, BIG = { talk: 0.9, tale: 0.86, name: 0.84, title: 0.9 }, STEP = 0.95, STEPS = 13, STOPS = ",.!?…:;";
export const SIDE = 0.4, HEAD = 0.14, ROUND = 0.27; // lề ngang, lề trên dưới và độ bo góc của tấm nền sau chữ, theo cỡ chữ
export const FOOT = 0.3675; // chân chữ nằm dưới giữa dòng từng này

/** Lời kể, lời thoại, chứ không phải tiêu đề hay bảng tên trên hình. */
export const spoken = (s) => !["title", "name"].includes(s.spot?.role);

const pens = {};
/** Hàm đo bề ngang chữ, tính theo cỡ chữ. */
export const ruler = (bold) => {
  const pen = (pens[bold] ??= Object.assign(document.createElement("canvas").getContext("2d"), { font: `${bold ? 700 : 400} 1000px "Be Vietnam Pro"`, fontKerning: "none" }));
  return (text) => pen.measureText(text).width / 1000;
};

/** Xếp từ vào ít dòng nhất có thể, các dòng dài gần bằng nhau, và nên xuống dòng ở dấu câu (stops: từ nào có dấu câu ở cuối). */
export function split(wide, space, stops, limit) {
  const n = wide.length, ends = [0], best = [new Map([[0, [0, -1]]])], rows = [];
  let count = 1, at = 0;
  wide.forEach((w, i) => { if (i && at + space + w > limit) { count++; at = w; } else at = i ? at + space + w : w; });
  if (count === 1) return [wide.map((_, i) => i)];
  for (const w of wide) ends.push(ends.at(-1) + w + space);
  const mean = (ends[n] - space * count) / count;
  for (let c = 0; c < count; c++) { // best[k].get(j): xếp j từ đầu vào k dòng thì xấu ít nhất là bao nhiêu, và dòng cuối bắt đầu từ đâu
    const row = new Map();
    for (const [i, [bad]] of best[c]) for (let j = i + 1; j <= n; j++) {
      const long = ends[j] - ends[i] - space;
      if (long > limit + 1e-6 && j > i + 1) break;
      const cost = bad + ((long - mean) / mean) ** 2 + (j === n || stops[j - 1] ? 0 : 0.25);
      if (!row.has(j) || cost < row.get(j)[0] - 1e-9) row.set(j, [cost, i]);
    }
    best.push(row);
  }
  for (let c = count, j = n; c > 0; c--) { const [, i] = best[c].get(j); rows.unshift(Array.from({ length: j - i }, (_, x) => i + x)); j = i; }
  return rows;
}

/** Xếp câu chữ Việt vào chỗ của câu gốc k trên hình w × h: {size, rows: [[chữ, x giữa, y giữa]], hull: [x, y, rộng, cao], plate: tấm nền hoặc null}. */
export function fit(text, k, w, h, zoom, wide) {
  zoom *= k.size || 1;
  const c = k.cell * h, real = (q) => [q[0] * w, q[1] * h, q[2] * w, q[3] * h], [bx, by, bw, bh] = real(k.box), [rx, ry, roomW, roomH] = real(k.room);
  const lines = text.split("\n").filter((l) => l.trim()).map((l) => l.trim().split(/\s+/)), lengths = lines.map((l) => l.map(wide)), stops = lines.map((l) => l.map((t) => STOPS.includes(t.at(-1))));
  const space = wide(" "), more = Math.max(1, k.size || 1), rw = roomW * more, rh = roomH * more, pad = k.plate ? 2 * SIDE : 0; // người dùng tự phóng to thì được lấn ra ngoài chỗ trống
  const big = k.cell > 0.085; // chữ hiệu ứng to đùng: thà nhỏ lại, giữ số dòng như cũ, còn hơn tràn ra che hết hình
  const soft = big ? Math.max(1.15 * bw, 0.5 * w) : k.role === "name" || k.role === "title" ? rw : Math.max(1.35 * bw, 11 * c * zoom), most = big ? Math.max(1, Math.floor(bh / (1.3 * c) + 0.5)) : 99;
  let size = BIG[k.role] * c * zoom, rows, width, high;
  search: for (let n = 0; n < STEPS; n++) {
    for (const limit of big ? [Math.min(rw, soft)] : [Math.min(rw, soft), rw]) {
      rows = lines.flatMap((line, i) => split(lengths[i], space, stops[i], limit / size - pad).map((row) => [row.map((j) => line[j]).join(" "), row.reduce((x, j) => x + lengths[i][j], 0) + space * (row.length - 1)]));
      width = Math.max(...rows.map((r) => r[1])) * size; high = rows.length * LEAD * size;
      if (width + pad * size <= limit + 0.01 && high <= rh + 0.01 && rows.length <= most) break search;
    }
    if (n < STEPS - 1) size *= STEP;
  }
  let x, top;
  if (k.at) [x, top] = [k.at[0] * w, k.at[1] * h - high / 2];
  else { // lời thoại mọc từ mép dưới lên để không che mặt người nói; chữ khác giữ đúng tâm cũ
    const half = (width + pad * size) / 2;
    x = 2 * half < roomW ? Math.min(Math.max(bx + bw / 2, rx + half), rx + roomW - half) : rx + roomW / 2;
    top = Math.min(Math.max(k.role === "talk" ? by + bh - high : by + (bh - high) / 2, ry), Math.max(ry, ry + roomH - high));
  }
  let plate = null;
  if (k.plate) {
    const [px, py, pw, ph] = real(k.plate);
    let x0 = x - width / 2 - SIDE * size, y0 = top - HEAD * size, x1 = x + width / 2 + SIDE * size, y1 = top + high + HEAD * size;
    if (!k.at) [x0, y0, x1, y1] = [Math.min(x0, px), Math.min(y0, py), Math.max(x1, px + pw), Math.max(y1, py + ph)];
    plate = [x0, y0, x1 - x0, y1 - y0];
  }
  return { size, rows: rows.map(([t], i) => [t, x, top + (i + 0.5) * LEAD * size]), hull: [x - width / 2, top, width, high], plate };
}

/** [màu chữ, màu viền, bề dày viền theo cỡ chữ]: theo chữ gốc, hoặc theo kiểu chữ của dự án. */
export function colors(k, style) {
  if (style.own === false && !k.plate) return [style.color, style.outline_color, Math.max(0.04, 0.035 * style.outline)];
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(k.fill.slice(i, i + 2), 16));
  return [k.fill, k.edge || (0.3 * r + 0.59 * g + 0.11 * b > 110 ? "#000000" : "#ffffff"), (Math.max(0.05, k.bord) * style.outline) / 3];
}

/** Đường đi [[giây, x, y]] đang ở đâu lúc t: [x, y]. */
export function shift(way, t) {
  if (!way?.length) return [0, 0];
  const i = way.findIndex((q) => q[0] > t);
  if (i < 1) return way.at(i).slice(1); // chưa bắt đầu thì đứng ở mốc đầu, đi hết rồi thì ở mốc cuối
  const [t0, x0, y0] = way[i - 1], [t1, x1, y1] = way[i], f = (t - t0) / (t1 - t0);
  return [x0 + (x1 - x0) * f, y0 + (y1 - y0) * f];
}
