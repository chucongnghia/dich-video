// Lấp một vùng che bằng màu nền nằm giữa các nét chữ, bản JavaScript của phần làm mờ trong render.cover_filters.
const R = 6, SOFT = 3;

/** Như bộ lọc median của ffmpeg: ở mỗi điểm, xếp các điểm quanh nó từ nhỏ tới lớn rồi lấy điểm đứng ở phần pick. */
function rank(src, w, h, pick) {
  const out = new Float32Array(w * h), count = new Uint16Array(256);
  for (let y = 0; y < h; y++) {
    const top = Math.max(0, y - R), low = Math.min(h - 1, y + R);
    let n = 0, at = 0, under = 0; // under: số điểm nhỏ hơn at
    const put = (x, d) => { for (let j = top * w + x; j <= low * w + x; j += w) { count[src[j]] += d; if (src[j] < at) under += d; } n += d * (low - top + 1); };
    count.fill(0);
    for (let x = 0; x < Math.min(R, w); x++) put(x, 1);
    for (let x = 0; x < w; x++) {
      if (x + R < w) put(x + R, 1);
      if (x > R) put(x - R - 1, -1);
      const want = pick * (n - 1);
      while (under > want) under -= count[--at];
      while (under + count[at] <= want) under += count[at++];
      out[y * w + x] = at;
    }
  }
  return out;
}

/** Trung bình trượt theo một chiều: count hàng, mỗi hàng len điểm cách nhau step. */
function slide(a, count, len, next, step) {
  const row = new Float32Array(len);
  for (let k = 0; k < count; k++) {
    const base = k * next;
    let sum = 0, n = 0;
    for (let i = 0; i < Math.min(SOFT, len); i++) { sum += a[base + i * step]; n++; }
    for (let i = 0; i < len; i++) {
      if (i + SOFT < len) { sum += a[base + (i + SOFT) * step]; n++; }
      if (i > SOFT) { sum -= a[base + (i - SOFT - 1) * step]; n--; }
      row[i] = sum / n;
    }
    for (let i = 0; i < len; i++) a[base + i * step] = row[i];
  }
}

/** Đổi hình nhỏ px (RGBA, w x h) thành màu nền của nó: chữ sáng thì lấy phần tối, chữ tối (dark) thì lấy phần sáng, rồi làm mờ. */
export function backdrop(px, w, h, dark) {
  const n = w * h, [y, u, v] = [0, 1, 2].map(() => new Uint8ClampedArray(n));
  for (let i = 0, j = 0; i < n; i++, j += 4) {
    const [r, g, b] = [px[j], px[j + 1], px[j + 2]], l = 0.299 * r + 0.587 * g + 0.114 * b;
    y[i] = l; u[i] = 128 + 0.564 * (b - l); v[i] = 128 + 0.713 * (r - l);
  }
  const [Y, U, V] = [rank(y, w, h, dark ? 0.7 : 0.3), rank(u, w, h, 0.5), rank(v, w, h, 0.5)];
  for (const a of [Y, U, V]) for (let k = 0; k < 2; k++) { slide(a, h, w, w, 1); slide(a, w, h, 1, w); }
  for (let i = 0, j = 0; i < n; i++, j += 4) {
    const l = Y[i], b = (U[i] - 128) / 0.564, r = (V[i] - 128) / 0.713;
    px[j] = l + r; px[j + 1] = l - 0.194 * b - 0.509 * r; px[j + 2] = l + b; px[j + 3] = 255;
  }
}
