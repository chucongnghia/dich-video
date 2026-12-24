import { memo, useRef } from "react";
import { clamp, clock } from "./api";

const LINE = 1.526; // libass tính cỡ chữ theo usWinAscent+usWinDescent của font, CSS tính theo em

/** Những khung [x, y, w, h] của vùng r đang che ở giây t. */
export const boxesAt = (r, t) => {
  if (r.span === "fit" && r.fit) return r.fit.filter((f) => t >= f[0] && t < f[1]).map((f) => f.slice(2, 6));
  if (r.span !== "all" && r.ranges && !r.ranges.some(([a, b]) => t >= a && t <= b)) return [];
  return [[r.x, r.y, r.w, r.h]];
};
/** Giây đầu tiên mà vùng r có che. */
export const firstTime = (r) => (r.span === "fit" && r.fit?.length ? r.fit[0][0] : r.span !== "all" && r.ranges?.length ? r.ranges[0][0] : 0);

function resize([x, y, w, h], corner, dx, dy, m = 0.015) {
  if (!corner) return [clamp(x + dx, 0, 1 - w), clamp(y + dy, 0, 1 - h), w, h];
  if (corner.includes("w")) { const nx = clamp(x + dx, 0, x + w - m); w += x - nx; x = nx; } else w = clamp(w + dx, m, 1 - x);
  if (corner.includes("n")) { const ny = clamp(y + dy, 0, y + h - m); h += y - ny; y = ny; } else h = clamp(h + dy, m, 1 - y);
  return [x, y, w, h];
}
/** Kéo khung. Khung ôm từng câu thì mọi câu dời hoặc giãn cùng một lượng. */
function moveRegion(r, corner, dx, dy) {
  const [x, y, w, h] = resize([r.x, r.y, r.w, r.h], corner, dx, dy);
  const fit = r.span === "fit" && r.fit ? r.fit.map((f) => [f[0], f[1], ...resize(f.slice(2, 6), corner, dx, dy), f[6]]) : r.fit;
  return { ...r, x, y, w, h, fit };
}

function RegionBox({ r, box: [x, y, w, h], selected, editable, onSelect, onChange, host }) {
  const drag = (corner) => (e) => {
    if (!editable) return;
    e.preventDefault(); e.stopPropagation();
    onSelect(r.id);
    const size = host.current.getBoundingClientRect(), sx = e.clientX, sy = e.clientY, el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const move = (ev) => onChange(moveRegion(r, corner, (ev.clientX - sx) / size.width, (ev.clientY - sy) / size.height));
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  };
  const nudge = (e) => {
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!d || !editable) return;
    e.preventDefault(); e.stopPropagation();
    onChange(moveRegion(r, "", d[0] * 0.004, d[1] * 0.004));
  };
  const line = r.kind === "subtitle" ? "border-sub" : "border-logo";
  // Mép mờ dần như khi xuất; chạm mép hình thì không mờ ở phía đó.
  const fade = (dir, a, b) => `linear-gradient(to ${dir}, ${a ? "transparent, #000 9%" : "#000"}, ${b ? "#000 91%, transparent" : "#000"})`;
  const mask = `${fade("right", x > 0.002, x + w < 0.998)}, ${fade("bottom", y > 0.002, y + h < 0.998)}`;
  const blur = `blur(${clamp(h * 28, 0.7, 2.4).toFixed(2)}cqh)`;
  return (
    <div role="button" tabIndex={editable ? 0 : -1} aria-label={`Khung che ${r.label}`} onPointerDown={drag("")} onKeyDown={nudge} onFocus={() => editable && onSelect(r.id)}
      className={`absolute touch-none ${editable ? `cursor-move border ${line} ${selected ? "border-2" : "border-dashed"}` : "pointer-events-none"}`}
      style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}>
      <div className={`absolute inset-0 ${r.mode === "box" ? "bg-black" : ""}`} style={r.mode === "box" ? undefined : { backdropFilter: blur, maskImage: mask, maskComposite: "intersect" }} />
      {editable && selected && ["nw", "ne", "sw", "se"].map((c) => (
        <span key={c} onPointerDown={drag(c)} className={`absolute size-3 touch-none rounded-sm border border-ink-950 bg-paper ${c.includes("n") ? "-top-1.5" : "-bottom-1.5"} ${c.includes("w") ? "-left-1.5" : "-right-1.5"} ${c === "nw" || c === "se" ? "cursor-nwse-resize" : "cursor-nesw-resize"}`} />
      ))}
    </div>
  );
}

export function Stage({ p, video, time, onTime, editing, sel, onSel, onRegion, raw }) {
  const host = useRef(null);
  const { width: w, height: h } = p.info;
  const seg = p.segments.find((s) => time >= s.start && time < s.end);
  const st = p.style, unit = Math.min(w, h) === w ? "cqw" : "cqh";
  const ow = (st.outline / 1080) * 100;
  const tick = (e) => {
    const v = e.target, cut = !v.paused && p.cuts.find(([a, b]) => v.currentTime >= a && v.currentTime < b - 0.05);
    if (cut) { if (cut[1] >= v.duration - 0.1) v.pause(); else v.currentTime = cut[1]; }
    onTime(v.currentTime);
  };
  return (
    <div className="flex justify-center rounded-xl bg-black [--tall:58dvh] lg:[--tall:max(20rem,calc(100dvh-12.5rem))]">
      <div ref={host} className="relative overflow-hidden" style={{ containerType: "size", aspectRatio: `${w}/${h}`, width: `min(100%, calc(var(--tall) * ${w / h}))` }}>
        <video ref={video} src={`/api/projects/${p.id}/video${p.has_proxy ? "?proxy" : ""}`} className="absolute inset-0 size-full" preload="auto" playsInline
          onTimeUpdate={tick} onSeeked={tick} onClick={(e) => (e.target.paused ? e.target.play() : e.target.pause())} />
        {!raw && p.regions.filter((r) => r.enabled).flatMap((r) => boxesAt(r, time).map((box, i) => (
          <RegionBox key={`${r.id}-${i}`} r={r} box={box} host={host} editable={editing} selected={sel === r.id} onSelect={onSel} onChange={onRegion} />
        )))}
        {!raw && seg?.vi && (p.voice.subs || !p.voice.on) && (
          <div className="pointer-events-none absolute inset-x-[5%] text-center" style={{ bottom: `${100 - st.y}%`, fontSize: `${st.size / LINE}${unit}`, lineHeight: LINE, color: st.color, fontWeight: st.bold ? 700 : 400, textWrap: "balance", whiteSpace: "pre-line" }}>
            <span style={st.box ? { background: `${st.outline_color}bf`, boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone", padding: "0 .3em" }
              : { WebkitTextStroke: `${ow * 2}${unit} ${st.outline_color}`, paintOrder: "stroke fill" }}>{seg.vi}</span>
          </div>
        )}
      </div>
    </div>
  );
}

const pct = (v, d) => `${(v / d) * 100}%`;
/** Phần không đổi khi video chạy; tách riêng để không vẽ lại cả nghìn vạch 60 lần mỗi giây. */
const Marks = memo(function Marks({ segments, cuts, d }) {
  return <>
    {segments.map((s) => <span key={s.id} className={`absolute top-2 bottom-2 rounded-[2px] ${s.vi ? "bg-ink-600" : "bg-logo/70"}`} style={{ left: pct(s.start, d), width: `max(1px, calc(${pct(s.end - s.start, d)} - 1px))` }} />)}
    {cuts.map(([a, b], i) => <span key={i} className="absolute inset-y-0 bg-[repeating-linear-gradient(135deg,var(--color-brand)_0_3px,transparent_3px_8px)] bg-ink-950/80" style={{ left: pct(a, d), width: pct(b - a, d) }} />)}
  </>;
});

export function Timeline({ p, time, onSeek, mark }) {
  const d = p.info.duration, ref = useRef(null);
  const at = (e) => { const b = ref.current.getBoundingClientRect(); onSeek(clamp((e.clientX - b.left) / b.width, 0, 1) * d); };
  return (
    <div ref={ref} role="slider" tabIndex={0} aria-label="Dòng thời gian" aria-valuemin={0} aria-valuemax={Math.round(d)} aria-valuenow={Math.round(time)} aria-valuetext={clock(time)}
      onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); at(e); }} onPointerMove={(e) => e.buttons === 1 && at(e)}
      className="relative h-9 cursor-pointer touch-none overflow-hidden rounded-lg bg-ink-850 select-none">
      <Marks segments={p.segments} cuts={p.cuts} d={d} />
      {mark != null && <span className="absolute inset-y-0 bg-brand/40" style={{ left: pct(Math.min(mark, time), d), width: pct(Math.abs(time - mark), d) }} />}
      <span className="absolute inset-y-0 w-0.5 bg-paper" style={{ left: pct(time, d) }} />
    </div>
  );
}
