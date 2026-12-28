import { spoken } from "./lettering";

async function call(method, url, body, opt = {}) {
  let r;
  try {
    r = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined, ...opt });
  } catch {
    throw new Error("Không kết nối được tới app. Kiểm tra cửa sổ đang chạy app còn mở không.");
  }
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    const m = Array.isArray(d.detail) ? d.detail.map((x) => x.msg.replace("Value error, ", "")).join("; ") : d.detail;
    throw new Error(m || `Lỗi ${r.status}`);
  }
  return r.json();
}
export const api = {
  get: (u) => call("GET", u),
  post: (u, b = {}) => call("POST", u, b),
  put: (u, b) => call("PUT", u, b),
  patch: (u, b, o) => call("PATCH", u, b, o),
  del: (u) => call("DELETE", u),
};

export function upload(file, onProgress, path = "/api/projects") {
  const x = new XMLHttpRequest();
  const done = new Promise((ok, fail) => {
    x.open("POST", `${path}?name=${encodeURIComponent(file.name)}`);
    x.setRequestHeader("Content-Type", "application/octet-stream");
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      let d = {};
      try { d = JSON.parse(x.responseText); } catch { /* máy chủ trả lỗi không phải JSON */ }
      x.status < 300 ? ok(d) : fail(new Error(d.detail || `Tải lên thất bại (${x.status})`));
    };
    x.onerror = () => fail(new Error("Mất kết nối khi tải file lên"));
    x.onabort = () => fail(new Error("Đã hủy tải lên"));
    x.send(file);
  });
  return { done, abort: () => x.abort() };
}

export const clock = (t, ms = false) => {
  const n = Math.max(0, Math.round(t * 1000));
  const h = Math.floor(n / 3600000), m = Math.floor(n / 60000) % 60, s = Math.floor(n / 1000) % 60;
  const p = (v, k = 2) => String(v).padStart(k, "0");
  return (h ? `${h}:${p(m)}` : p(m)) + `:${p(s)}` + (ms ? `.${p(n % 1000, 3)}` : "");
};
export const times = (v) => `×${v.toFixed(2).replace(".", ",")}`;
export const unclock = (s) => {
  const parts = s.trim().replace(",", ".").split(":").map(Number);
  if (!parts.length || parts.length > 3 || parts.some((v) => !Number.isFinite(v) || v < 0)) return null;
  return parts.reduce((a, v) => a * 60 + v, 0);
};
export const bytes = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1).replace(".", ",")} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
/** Thời gian còn lại, ước theo tốc độ từ đầu bước tới giờ. */
export const remain = (p) => {
  if (!(p.elapsed > 5) || p.progress < 0.04) return "";
  const s = (p.elapsed * (1 - p.progress)) / p.progress;
  return s < 50 ? "còn dưới 1 phút" : s < 5400 ? `còn khoảng ${Math.round(s / 60)} phút` : `còn khoảng ${Math.round(s / 3600)} giờ`;
};
export const isBusy = (p) => p?.status === "queued" || p?.status === "running";
export const nextId = (l) => l.reduce((m, x) => Math.max(m, x.id), 0) + 1;
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

/** Nạp .srt vào video có chữ rải khắp hình: câu nào trùng giờ với câu cũ thì đứng đúng chỗ cũ; tiêu đề, bảng tên và khung che chữ gốc giữ nguyên. */
export function keepSpots(old, list) {
  if (!old.some((s) => s.spot)) return list;
  const free = [...list], keep = [];
  for (const s of old) {
    const i = spoken(s) ? free.findIndex((x) => Math.abs(x.start - s.start) < 0.06) : -1;
    if (i >= 0) { const [x] = free.splice(i, 1); keep.push({ ...s, end: x.end, zh: x.zh || s.zh, vi: x.vi }); }
    else if (s.spot) keep.push(spoken(s) ? { ...s, vi: "" } : s);
  }
  const id = nextId(old);
  return [...keep, ...free.map((x, i) => ({ ...x, id: id + i }))].sort((a, b) => a.start - b.start);
}

/** Đọc file .srt (UTF-8, UTF-16 hoặc GBK). Câu có chữ Hán là câu gốc, còn lại là câu dịch. */
export async function readSrt(file, duration) {
  const buf = await file.arrayBuffer(), b = new Uint8Array(buf);
  let text;
  if (b[0] === 0xff && b[1] === 0xfe) text = new TextDecoder("utf-16le").decode(buf);
  else if (b[0] === 0xfe && b[1] === 0xff) text = new TextDecoder("utf-16be").decode(buf);
  else try { text = new TextDecoder("utf-8", { fatal: true }).decode(buf); } catch { text = new TextDecoder("gb18030").decode(buf); }
  const out = [];
  for (const block of text.replace(/\r/g, "").split(/\n\s*\n/)) {
    const lines = block.trim().split("\n"), i = lines.findIndex((l) => l.includes("-->"));
    if (i < 0) continue;
    const [a, z] = lines[i].split("-->").map((x) => unclock(x.trim().split(/\s/)[0]));
    const words = lines.slice(i + 1).map((l) => l.replace(/<[^>]+>|\{\\[^}]*\}/g, "").trim()).filter(Boolean);
    const zh = words.filter((l) => /[\u3400-\u9fff]/.test(l)).join(" "), vi = words.filter((l) => !/[\u3400-\u9fff]/.test(l)).join("\n");
    if (a !== null && z !== null && Math.min(z, duration) > a && words.length) out.push({ start: a, end: Math.min(z, duration), zh: zh.slice(0, 2000), vi: vi.slice(0, 2000), src: "manual" });
  }
  return out.sort((x, y) => x.start - y.start).map((s, i) => ({ id: i + 1, ...s }));
}
