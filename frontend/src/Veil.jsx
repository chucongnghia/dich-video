import { useEffect, useRef } from "react";
import { backdrop } from "./backdrop";
import { boxesAt, covered, lineOf } from "./cover";

const SMALL = 240; // cạnh dài của hình thu nhỏ để tính màu lấp, như render.veil

/** Trả về hàm vẽ(video, holes, tones), ngoài các khung thì để trong suốt.
    holes: khung [x, y, rộng, cao] lấp bằng màu lấy từ xung quanh, như render.veil.
    tones: khung [x, y, rộng, cao, chữ tối?, dòng chữ cao mấy phần hình] lấp bằng màu nền giữa các nét chữ, như render.cover_filters. */
function painter(out) {
  const pens = [], near = document.createElement("canvas").getContext("2d"), read = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  let from = "";
  const setup = (v) => {
    from = `${v.videoWidth}x${v.videoHeight}`;
    const k = SMALL / Math.max(v.videoWidth, v.videoHeight);
    let w = Math.max(2, Math.round(v.videoWidth * k)), h = Math.max(2, Math.round(v.videoHeight * k));
    [out.width, out.height] = [2 * w, 2 * h];
    pens.length = 0;
    for (;;) {
      const pen = Object.assign(document.createElement("canvas"), { width: w, height: h }).getContext("2d");
      pen.imageSmoothingQuality = pens.length ? "low" : "medium"; // lần đầu thu nhỏ nhiều nên cần lấy trung bình cho kỹ
      pens.push(pen);
      if (w === 1 && h === 1) return;
      [w, h] = [Math.ceil(w / 2), Math.ceil(h / 2)];
    }
  };
  const draw = (pen, image, mode = "source-over") => { pen.globalCompositeOperation = mode; pen.drawImage(image, 0, 0, pen.canvas.width, pen.canvas.height); };
  const cut = (pen, holes, mode, grow) => {
    const { width: w, height: h } = pen.canvas;
    pen.globalCompositeOperation = mode;
    for (const [x, y, a, b] of holes) pen.fillRect(x * w - grow, y * h - grow, a * w + 2 * grow, b * h + 2 * grow);
  };
  const fill = (pen, v, holes) => {
    draw(pens[0], v, "copy");
    cut(pens[0], holes, "destination-out", 1); // nới thêm một điểm vì lúc thu nhỏ, nét chữ lem ra mép khung
    // Đi xuống: mỗi tầng nhỏ bằng nửa tầng trước, chỗ thủng nhận dần màu từ mép vào. Vẽ chồng lên chính nó để màu loãng đậm lại.
    for (let i = 1; i < pens.length; i++) { draw(pens[i], pens[i - 1].canvas, "copy"); for (let n = i === pens.length - 1 ? 6 : 2; n; n--) draw(pens[i], pens[i].canvas); }
    // Đi lên: chỗ nào tầng này còn thủng thì lót màu của tầng dưới.
    for (let i = pens.length - 2; i >= 0; i--) draw(pens[i], pens[i + 1].canvas, "destination-over");
    pen.fillStyle = "#000";
    cut(pen, holes, "source-over", 0.5);
    draw(pen, pens[0].canvas, "source-in");
  };
  const tone = (pen, v, [x, y, w, h, dark, high]) => {
    const { videoWidth: W, videoHeight: H } = v, line = Math.max(8, high * H), k = Math.max(1, line / 12), pad = 0.9 * line;
    const a = Math.max(0, x * W - pad), b = Math.max(0, y * H - pad), wide = Math.min(W, (x + w) * W + pad) - a, tall = Math.min(H, (y + h) * H + pad) - b;
    const m = Math.max(16, Math.round(wide / k)), n = Math.max(16, Math.round(tall / k));
    for (const { canvas: c } of [near, read]) if (c.width !== m || c.height !== n) [c.width, c.height] = [m, n];
    near.imageSmoothingQuality = "medium"; near.globalCompositeOperation = read.globalCompositeOperation = "copy";
    near.drawImage(v, a, b, wide, tall, 0, 0, m, n);
    read.drawImage(near.canvas, 0, 0);
    const image = read.getImageData(0, 0, m, n);
    backdrop(image.data, m, n, dark);
    read.putImageData(image, 0, 0);
    // Mép khung nhạt dần qua ba nấc; chỗ khung chạm mép hình thì vẽ lố ra ngoài cho khỏi nhạt.
    const { width: sx, height: sy } = out, soft = Math.max(1.5, Math.min(14, 0.1 * line)) * sx / W;
    for (const [grow, alpha] of [[soft, 0.33], [0, 0.5], [-soft, 1]]) {
      const l = x <= 0.002 ? -9 : x * sx - grow, t = y <= 0.002 ? -9 : y * sy - grow;
      pen.save(); pen.globalAlpha = alpha; pen.beginPath();
      pen.rect(l, t, (x + w >= 0.998 ? sx + 9 : (x + w) * sx + grow) - l, (y + h >= 0.998 ? sy + 9 : (y + h) * sy + grow) - t); pen.clip();
      pen.drawImage(read.canvas, a / W * sx, b / H * sy, wide / W * sx, tall / H * sy);
      pen.restore();
    }
  };
  return (v, holes, tones) => {
    const pen = out.getContext("2d");
    if (from !== `${v.videoWidth}x${v.videoHeight}`) setup(v);
    pen.globalCompositeOperation = "copy";
    pen.fillStyle = "transparent"; pen.fillRect(0, 0, out.width, out.height);
    if (holes.length) fill(pen, v, holes);
    pen.globalCompositeOperation = "source-over";
    for (const t of tones) tone(pen, v, t);
  };
}

/** Xóa chữ gốc, watermark và những vùng che ngay trên hình đang xem. */
export function Veil({ p, video }) {
  const ref = useRef(null), now = useRef(p), redraw = useRef(() => {});
  now.current = p;
  useEffect(() => {
    const v = video.current, paint = painter(ref.current), steady = "requestVideoFrameCallback" in v;
    let id = 0, last = 0;
    const show = (t) => {
      const { segments, regions, info } = now.current, at = (last = t) + 0.5 / (info.fps || 30);
      const holes = covered(segments, at), tones = [];
      for (const r of regions) if (r.enabled && r.mode !== "box") for (const b of boxesAt(r, at)) r.mode === "blur" && r.span !== "path" ? tones.push([...b, lineOf(r)]) : holes.push(b);
      if (v.readyState > 1) paint(v, holes, tones);
    };
    // Vẽ đúng lúc trình duyệt đưa ra từng khung hình, nên lớp xóa không chậm hơn hình.
    const next = () => { id = steady ? v.requestVideoFrameCallback((_, frame) => { show(frame.mediaTime); next(); }) : requestAnimationFrame(() => { if (v.currentTime !== last) show(v.currentTime); next(); }); };
    const fresh = () => { const fps = now.current.info.fps || 30; show(Math.floor(v.currentTime * fps + 0.01) / fps); };
    redraw.current = () => show(last);
    fresh(); next();
    v.addEventListener("loadeddata", fresh); v.addEventListener("seeked", fresh);
    return () => { steady ? v.cancelVideoFrameCallback(id) : cancelAnimationFrame(id); v.removeEventListener("loadeddata", fresh); v.removeEventListener("seeked", fresh); };
  }, [video]);
  useEffect(() => redraw.current(), [p.segments, p.regions]);
  return <canvas ref={ref} className="pointer-events-none absolute inset-0 size-full" />;
}
