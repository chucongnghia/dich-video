import { memo, useEffect, useRef, useState } from "react";
import { clamp, clock } from "./api";
import { DIM, GAP, H, RICH, SAFE, SCREENS, W, place, seat } from "./canvas";
import { boxesAt, moveRegion } from "./cover";
import { spoken } from "./lettering";
import { Spots } from "./Spots";
import { Desktop, Phone } from "./Tiktok";
import { Veil } from "./Veil";

const LINE = 1.526; // libass tính cỡ chữ theo usWinAscent+usWinDescent của font, CSS tính theo em
const DROP = 0.1305; // cũng vì hai số đó mà trong cùng một dòng, libass đặt chữ thấp hơn CSS từng này em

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
  return (
    <div role="button" tabIndex={editable ? 0 : -1} aria-label={`Khung che ${r.label}`} onPointerDown={drag("")} onKeyDown={nudge} onFocus={() => editable && onSelect(r.id)}
      className={`absolute touch-none ${r.mode === "box" ? "bg-black" : ""} ${editable ? `cursor-move border ${line} ${selected ? "border-2" : "border-dashed"}` : "pointer-events-none"}`}
      style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}>
      {editable && selected && ["nw", "ne", "sw", "se"].map((c) => (
        <span key={c} onPointerDown={drag(c)} className={`absolute size-3 touch-none rounded-sm border border-ink-950 bg-paper ${c.includes("n") ? "-top-1.5" : "-bottom-1.5"} ${c.includes("w") ? "-left-1.5" : "-right-1.5"} ${c === "nw" || c === "se" ? "cursor-nwse-resize" : "cursor-nesw-resize"}`} />
      ))}
    </div>
  );
}

/** Nền khung dọc: hình đang chiếu phóng to, làm mờ và tối đi, giống cách ffmpeg làm lúc xuất. */
function Backdrop({ video, c, time }) {
  const ref = useRef(null), [n, redraw] = useState(0);
  useEffect(() => {
    const v = video.current, f = () => redraw((x) => x + 1), when = ["loadeddata", "seeked"];
    when.forEach((e) => v.addEventListener(e, f));
    return () => when.forEach((e) => v.removeEventListener(e, f));
  }, [video]);
  useEffect(() => {
    const v = video.current, w = v?.videoWidth, h = v?.videoHeight * (1 - (c.cut_top + c.cut_bottom) / 100);
    if (!w) return;
    const k = Math.min(w / 9, h / 16), g = ref.current.getContext("2d"), from = [(w - 9 * k) / 2, (v.videoHeight * c.cut_top) / 100 + (h - 16 * k) / 2, 9 * k, 16 * k];
    g.drawImage(v, ...from, 0, 0, 54, 96); // lót rộng ra ngoài mép khung, để làm mờ xong mép không bị tối
    g.drawImage(v, ...from, 4.5, 8, 45, 80);
  }, [time, n, c.cut_top, c.cut_bottom, video]);
  return <canvas ref={ref} width={54} height={96} className="absolute -top-[10%] -left-[10%] size-[120%]" style={{ filter: `blur(4.4cqw) brightness(${DIM}) saturate(${RICH})` }} />;
}

/** Địa chỉ ảnh tiêu đề do máy chủ vẽ. Vẽ xong ảnh mới thì mới thay ảnh cũ, để đang gõ không bị chớp. */
function useTitle(c) {
  const want = c?.text.trim() ? `/api/title.png?c=${encodeURIComponent(JSON.stringify(Object.fromEntries(["text", "font", "size", "color", "accent", "edge", "box"].map((k) => [k, c[k]]))))}` : "";
  const [src, setSrc] = useState("");
  useEffect(() => {
    if (!want) return setSrc("");
    let on = true;
    const t = setTimeout(() => { const im = new Image(); im.onload = () => on && setSrc(want); im.onerror = () => on && setSrc(""); im.src = want; }, src ? 60 : 0);
    return () => { on = false; clearTimeout(t); };
  }, [want]);
  return src;
}

/** view: "" là chỉ hiện video, "phone" và "pc" là đặt trong màn hình TikTok. onCanvas: đang mở thẻ Tiêu đề thì kéo được tiêu đề lên xuống.
    onSpot: kéo được chữ Việt trên hình; pick: câu vừa bấm vào. */
export function Stage({ p, frame, video, time, onTime, editing, sel, onSel, onRegion, raw, view, onCanvas, pick, onPick, onSpot }) {
  const host = useRef(null), sky = useRef(null);
  const { width: w, height: h } = p.info, st = p.style;
  const c = p.canvas?.on && !raw && !editing ? p.canvas : null, title = useTitle(c);
  const [cw, ch] = c ? [W, H] : [w, h]; // cỡ của cả khung hình
  const [x, y, vw, vh] = c ? place(c, w, h) : [0, 0, w, h], keep = c ? 100 - c.cut_top - c.cut_bottom : 100;
  const read = p.voice.subs || !p.voice.on; // có thuyết minh mà chọn không hiện phụ đề thì chỉ còn tiêu đề và bảng tên
  const seg = read && p.segments.find((s) => !s.spot && time >= s.start && time < s.end);
  const unit = Math.min(cw, ch) === cw ? "cqw" : "cqh", ow = (st.outline / 1080) * 100;
  const low = c ? y + Math.min(0.985 * vh, (Math.max(0, st.y - c.cut_top) / keep) * vh) : (h * st.y) / 100; // mép dưới của phụ đề, tính như app/render.py
  const line = c?.subs === "below" ? { top: `${(Math.min(y + vh + GAP, H - 2.5 * (st.size / 100) * W) / H) * 100}%` } : { bottom: `${(1 - low / ch) * 100}%` };
  const [pw, ph] = SCREENS[view] || [cw, ch], [sx, sy, sw, sh] = view ? seat(view, cw / ch) : [0, 0, cw, ch];
  const box = (l, t, a, b, pw, ph) => ({ left: `${(l / pw) * 100}%`, top: `${(t / ph) * 100}%`, width: `${(a / pw) * 100}%`, height: `${(b / ph) * 100}%` });
  const tick = (e) => {
    const v = e.target, cut = !v.paused && p.cuts.find(([a, b]) => v.currentTime >= a && v.currentTime < b - 0.05);
    if (cut) { if (cut[1] >= v.duration - 0.1) v.pause(); else v.currentTime = cut[1]; }
    onTime(v.currentTime);
  };
  const lift = (e) => { // kéo tiêu đề trong khoảng trống phía trên hình
    const el = e.currentTarget, from = e.clientY, pos = c.pos, room = sky.current.clientHeight - el.clientHeight;
    if (room <= 0) return;
    e.preventDefault(); el.setPointerCapture(e.pointerId);
    const move = (ev) => onCanvas({ pos: Math.round(clamp(pos + ((ev.clientY - from) / room) * 100, 0, 100)) }, "canvas:pos");
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  };
  const caption = (p.canvas?.text || p.name).replaceAll("*", "").replace(/\s+/g, " ").trim();
  // Bo góc màn hình bằng clipPath: dùng borderRadius thì Chrome vẽ hỏng những khung che nằm bên trong.
  return (
    <div ref={frame} className="flex items-center justify-center rounded-xl bg-black [--tall:58dvh] lg:[--tall:max(20rem,calc(100dvh-12.5rem))] [&:fullscreen]:[--tall:100dvh]">
      <div className={`relative overflow-hidden ${view === "pc" ? "rounded-xl bg-white" : ""}`} style={{ containerType: "size", aspectRatio: `${pw}/${ph}`, width: `min(100%, calc(var(--tall) * ${pw / ph}))`, clipPath: view === "phone" ? "inset(0 round 11.5% / 5.3%)" : undefined }}>
        <div className="absolute overflow-hidden bg-black" style={{ ...box(sx, sy, sw, sh, pw, ph), containerType: "size", clipPath: view === "pc" ? "inset(0 round 1.11cqw)" : undefined, background: c && c.back !== "blur" ? c.back : undefined }}>
          {c?.back === "blur" && <Backdrop video={video} c={c} time={time} />}
          <div className="absolute overflow-hidden" style={box(x, y, vw, vh, cw, ch)}>
            <div ref={host} className="absolute inset-x-0" style={{ containerType: "size", top: `${c ? (-c.cut_top / keep) * 100 : 0}%`, height: `${10000 / keep}%` }}>
              <video ref={video} src={`/api/projects/${p.id}/video${p.has_proxy ? "?proxy" : ""}`} className="absolute inset-0 size-full" preload="auto" playsInline
                onTimeUpdate={tick} onSeeked={tick} onClick={(e) => (e.target.paused ? e.target.play() : e.target.pause())} />
              {!raw && <Veil p={p} video={video} />}
              {!raw && p.regions.filter((r) => r.enabled && (editing || r.mode === "box")).flatMap((r) => boxesAt(r, time).map((b, i) => (
                <RegionBox key={`${r.id}-${i}`} r={r} box={b} host={host} editable={editing} selected={sel === r.id} onSelect={onSel} onChange={onRegion} />
              )))}
              {!raw && <Spots segments={read ? p.segments : p.segments.filter((s) => !spoken(s))} style={st} info={p.info} time={time} pick={pick} onPick={onPick} onChange={onSpot} />}
            </div>
          </div>
          {c && title && <div ref={sky} className="pointer-events-none absolute inset-x-0 top-0 flex flex-col" style={{ height: `${(Math.max(0, y) / H) * 100}%` }}>
            <span style={{ flexGrow: c.pos }} />
            <img src={title} alt={caption} draggable={false} onPointerDown={onCanvas ? lift : undefined} className={`w-full shrink-0 ${onCanvas ? "pointer-events-auto cursor-ns-resize touch-none" : ""}`} />
            <span style={{ flexGrow: 100 - c.pos }} />
          </div>}
          {!raw && seg?.vi && (
            <div className="pointer-events-none absolute text-center" style={{ ...line, insetInline: c ? `${(1 - SAFE) * 50}%` : "5%", fontSize: `${st.size / LINE}${unit}`, lineHeight: LINE, translate: `0 ${DROP}em`, color: st.color, fontWeight: st.bold ? 700 : 400, textWrap: "balance", whiteSpace: "pre-line" }}>
              <span style={st.box ? { background: `${st.outline_color}bf`, boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone", padding: "0 .3em" }
                : { WebkitTextStroke: `${ow * 2}${unit} ${st.outline_color}`, paintOrder: "stroke fill" }}>{seg.vi}</span>
            </div>
          )}
        </div>
        {view === "phone" && <Phone caption={caption} seat={[sx, sy, sw, sh]} wide={cw > ch} />}
        {view === "pc" && <Desktop caption={caption} seat={[sx, sy, sw, sh]} />}
      </div>
    </div>
  );
}

const pct = (v, d) => `${(v / d) * 100}%`;
/** Phần không đổi khi video chạy; tách riêng để không vẽ lại cả nghìn vạch 60 lần mỗi giây. */
const Marks = memo(function Marks({ segments, cuts, d }) {
  return <>
    {segments.filter(spoken).map((s) => <span key={s.id} className={`absolute top-2 bottom-2 rounded-[2px] ${s.vi ? "bg-ink-600" : "bg-logo/70"}`} style={{ left: pct(s.start, d), width: `max(1px, calc(${pct(s.end - s.start, d)} - 1px))` }} />)}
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
