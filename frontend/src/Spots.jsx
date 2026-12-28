import { useEffect, useState } from "react";
import { clamp } from "./api";
import { FOOT, ROUND, colors, fit, ruler, shift } from "./lettering";

let ready = false; // phông chữ tải xong chưa: chưa xong mà đo thì sai bề ngang
const fits = new WeakMap(); // mỗi câu chỉ xếp chữ lại khi câu đó hoặc kiểu chữ đổi, không phải ở từng khung hình
function laid(s, { size, bold }, w, h) {
  const key = `${size} ${bold} ${ready} ${w}x${h}`, old = fits.get(s);
  if (old?.key === key) return old.got;
  const got = fit(s.vi, s.spot, w, h, size / 6.6, ruler(bold));
  fits.set(s, { key, got });
  return got;
}

function Spot({ s, style, w, h, time, picked, onPick, onChange }) {
  const { size, rows, hull: [x, y, wide, high], plate } = laid(s, style, w, h), [fill, edge, bord] = colors(s.spot, style), [dx, dy] = shift(s.spot.path, time);
  const mid = [x + wide / 2, y + high / 2], pad = 0.18 * size, [bx, by, bw, bh] = plate || [x - pad, y, wide + 2 * pad, high], at = s.spot.at || [mid[0] / w, mid[1] / h];
  const text = (look) => rows.map(([t, cx, cy], i) => <text key={i} x={cx} y={cy + FOOT * size} {...look}>{t}</text>);
  const drag = (corner) => (e) => { // kéo chữ thì dời, kéo góc thì to nhỏ
    e.preventDefault(); e.stopPropagation();
    onPick(s.id);
    const el = e.currentTarget, all = el.ownerSVGElement.getBoundingClientRect(), k = w / all.width, from = [e.clientX, e.clientY], old = s.spot.size || 1;
    const far = (ev) => Math.hypot((ev.clientX - all.left) * k - mid[0] - dx * w, (ev.clientY - all.top) * k - mid[1] - dy * h), first = far(e);
    el.setPointerCapture(e.pointerId);
    const move = (ev) => {
      const mx = (ev.clientX - from[0]) * k, my = (ev.clientY - from[1]) * k;
      if (corner) onChange(s.id, { at, size: +clamp((old * far(ev)) / first, 0.3, 4).toFixed(3) });
      else if (Math.hypot(mx, my) > 3 * k || s.spot.at) onChange(s.id, { at: [clamp(at[0] + mx / w, 0, 1), clamp(at[1] + my / h, 0, 1)].map((v) => +v.toFixed(4)) });
    };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  };
  const nudge = (e) => {
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key], z = { "+": 1.05, "=": 1.05, "-": 1 / 1.05 }[e.key];
    if (!d && !z) return;
    e.preventDefault(); e.stopPropagation();
    onChange(s.id, d ? { at: [clamp(at[0] + d[0] * 0.004, 0, 1), clamp(at[1] + d[1] * 0.004, 0, 1)] } : { at, size: clamp((s.spot.size || 1) * z, 0.3, 4) });
  };
  return (
    <g transform={dx || dy ? `translate(${dx * w} ${dy * h})` : undefined} fontSize={size}>
      {plate ? <rect x={bx} y={by} width={bw} height={bh} rx={ROUND * size} fill={edge} /> : text({ fill: edge, stroke: edge, strokeWidth: 2 * bord * size })}
      {text({ fill })}
      {onChange && <>
        <rect x={bx} y={by} width={bw} height={bh} rx={0.1 * size} role="button" tabIndex={0} aria-label={`Chữ trên hình: ${s.vi}`} onPointerDown={drag(false)} onKeyDown={nudge} onFocus={() => onPick(s.id)} vectorEffect="non-scaling-stroke"
          className={`pointer-events-auto cursor-move touch-none fill-transparent outline-none ${picked ? "stroke-brand-hi stroke-2" : "stroke-transparent hover:stroke-paper/80"}`} strokeDasharray={picked ? undefined : "5 4"} />
        {picked && <circle cx={bx + bw} cy={by + bh} r={w / 130} onPointerDown={drag(true)} className="pointer-events-auto cursor-nwse-resize touch-none fill-paper stroke-ink-950" strokeWidth={w / 700}><title>Kéo để phóng to, thu nhỏ</title></circle>}
      </>}
    </g>
  );
}

/** Chữ Việt nằm đúng chỗ chữ gốc trên hình, tính bằng điểm ảnh của video như lúc xuất. Không có onChange thì chỉ xem. */
export function Spots({ segments, style, info: { width: w, height: h }, time, pick, onPick, onChange }) {
  const [, redraw] = useState(ready);
  useEffect(() => { if (!ready) Promise.all([400, 700].map((n) => document.fonts.load(`${n} 100px "Be Vietnam Pro"`, "Ế"))).finally(() => { ready = true; redraw(true); }); }, []);
  const now = segments.filter((s) => s.spot && s.vi.trim() && time >= s.start && time < s.end);
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="pointer-events-none absolute inset-0 size-full" textAnchor="middle" strokeLinejoin="round" style={{ fontWeight: style.bold ? 700 : 400, fontKerning: "none" }}>
      {now.map((s) => <Spot key={s.id} s={s} style={style} w={w} h={h} time={time} picked={!!onChange && pick === s.id} onPick={onPick} onChange={onChange} />)}
    </svg>
  );
}
