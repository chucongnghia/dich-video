import { useEffect, useRef, useState } from "react";
import { AudioLines, Check, Pause, Play } from "lucide-react";
import { api, clock } from "./api";
import { Switch } from "./ui";

export const FAST = 1.5; // từ tốc độ này trở lên thì báo cho người dùng biết là đọc vội

/** Giây t của video gốc nằm ở đâu sau khi cắt: giọng đọc xếp giờ theo video đã cắt. */
function afterCuts(t, cuts) {
  let out = t, end = 0;
  for (const [a, b] of cuts) { // đã xếp theo giờ, có thể chồng lên nhau
    if (a >= t) break;
    out -= Math.max(0, Math.min(t, b) - Math.max(a, end));
    end = Math.max(end, b);
  }
  return out;
}
/** Tiếng gốc còn bao nhiêu phần ở giây t, đúng như đường âm lượng lúc xuất. */
function level(t, { quiet, fade: [down, up] }, low) {
  const r = quiet.find(([a, b]) => t > a - down && t < b + up);
  return r ? low + (1 - low) * Math.max(0, (r[0] - t) / down, (t - r[1]) / up) : 1;
}

/** Phát giọng đọc cùng video ngay trong trang sửa. Trả về giờ đọc từng câu, hoặc null nếu chưa có giọng đọc. */
export function useVoice(p, url, video, muted, raw) {
  const [plan, setPlan] = useState(null);
  const at = p?.voice_at, on = !!p?.voice.on, loaded = !!p?.info.duration, now = useRef(null);
  now.current = { p, plan, muted, raw };
  useEffect(() => {
    setPlan(null);
    if (!at) return;
    let stop = false;
    api.get(`${url}/voice`).then((d) => !stop && setPlan(d), () => {});
    return () => { stop = true; };
  }, [url, at]);
  useEffect(() => {
    const v = video.current;
    if (!v || !on || !at) return;
    const a = new Audio(`${url}/voice.m4a?v=${at}`);
    let id = 0;
    const sync = () => {
      cancelAnimationFrame(id);
      const { p, plan, muted, raw } = now.current, { volume, original } = p.voice, t = afterCuts(v.currentTime, p.cuts);
      const top = Math.max(1, volume), quiet = raw || !plan; // trình duyệt không cho to quá 1 nên hạ cả hai xuống theo tỉ lệ
      v.volume = quiet ? 1 : level(t, plan, original) / top;
      a.volume = volume / top;
      a.muted = muted || quiet;
      if (!v.paused && !v.seeking && v.readyState > 2 && t < a.duration) {
        if (Math.abs(a.currentTime - t) > 0.12) a.currentTime = t;
        if (a.paused) a.play().catch(() => {});
      } else a.pause();
      if (!v.paused) id = requestAnimationFrame(sync);
    };
    const events = ["play", "pause", "seeking", "waiting", "timeupdate"]; // timeupdate vẫn chạy khi thẻ trình duyệt bị che
    events.forEach((e) => v.addEventListener(e, sync));
    sync();
    return () => { cancelAnimationFrame(id); events.forEach((e) => v.removeEventListener(e, sync)); a.pause(); a.removeAttribute("src"); a.load(); v.volume = 1; };
  }, [url, at, on, loaded, video]);
  return on ? plan : null;
}

const SLIDERS = [["speed", "Tốc độ đọc", 0.8, 1.6, 0.05, (v) => `×${v.toFixed(2).replace(".", ",")}`, "Chỗ nào nhiều chữ quá thì app tự đọc nhanh hơn mức này."],
  ["volume", "Độ to giọng đọc", 0.3, 2, 0.05, (v) => `${Math.round(v * 100)}%`],
  ["original", "Tiếng gốc trong lúc đọc", 0, 1, 0.05, (v) => (v ? `${Math.round(v * 100)}%` : "Tắt hẳn")]];

export function VoicePanel({ p, voices, plan, locked, change, job, onFix, onDefault }) {
  const v = p.voice, set = (o, tag) => change("voice", (x) => ({ ...x, ...o }), tag);
  const [heard, setHeard] = useState(""); // giọng đang nghe thử
  const sample = useRef(null);
  const stop = () => { sample.current?.pause(); sample.current = null; setHeard(""); };
  useEffect(() => () => sample.current?.pause(), []);
  const listen = (id) => {
    stop();
    if (id === heard) return;
    const a = sample.current = new Audio(`/giong/${id}.m4a`);
    a.onended = stop;
    a.play().then(() => setHeard(id), () => {});
  };
  const say = p.segments.filter((s) => s.vi.trim() && !s.mute).length;
  const ok = p.voice_ready && !locked;
  const by = new Map(p.segments.map((s) => [s.id, s]));
  const hard = plan ? [...plan.lost.map((id) => [by.get(id), 0]), ...plan.lines.filter((l) => l.speed >= FAST).map((l) => [by.get(l.id), l.speed])]
    .filter(([s]) => s).sort((a, b) => a[0].start - b[0].start) : [];
  return <>
    <div className="flex items-start justify-between gap-4">
      <div><p className="text-sm font-medium">Đọc thuyết minh tiếng Việt</p><p className="mt-1 text-xs text-mute">Một giọng Việt đọc phụ đề đã dịch, tiếng gốc tự nhỏ lại trong lúc đọc.</p></div>
      <Switch label="Đọc thuyết minh tiếng Việt" checked={v.on} disabled={locked} onChange={(on) => set({ on })} />
    </div>
    {v.on && <>
      <div className={`rounded-xl p-3 text-sm ${ok ? "bg-ok/10" : "bg-ink-850"}`}>
        <p className={`flex gap-2 ${ok ? "text-ok" : ""}`}>{ok && <Check className="mt-0.5 size-4 shrink-0" />}{
          locked ? "Đang xử lý, đợi xong rồi chỉnh tiếp." : !say ? "Chưa có câu nào được dịch để đọc."
            : ok ? "Giọng đọc đã khớp với phụ đề. Bấm phát video để nghe." : p.voice_at ? "Phụ đề hoặc giọng đã đổi, giọng đọc chưa theo kịp." : "Chưa tạo giọng đọc. Tạo để nghe thử ở đây, hoặc cứ xuất video, app sẽ tự tạo."}</p>
        {!locked && !ok && say > 0 && <button className="btn btn-main mt-3 w-full" onClick={() => { stop(); job("voice"); }}><AudioLines className="size-4" /> {p.voice_at ? "Cập nhật giọng đọc" : `Tạo giọng đọc (${say} câu)`}</button>}
      </div>
      <fieldset disabled={locked} className="space-y-5">
        <div role="radiogroup" aria-label="Giọng đọc" className="space-y-4">{[["Người lớn", false], ["Trẻ con, hồn nhiên", true]].map(([group, kid]) => (
          <div key={group} role="group" aria-label={group}><p className="mb-2 text-xs font-medium text-mute">{group}</p><div className="grid grid-cols-2 gap-2">{voices.filter((x) => !!x.kid === kid).map(({ id, name, sex }) => (
          <div key={id} className={`flex items-center gap-1 rounded-xl p-1.5 ring-1 transition ${v.name === id ? "bg-ink-800 ring-brand" : "bg-ink-850 ring-ink-800 hover:ring-ink-600"}`}>
            <button className="icon-btn shrink-0" aria-label={heard === id ? "Dừng nghe thử" : `Nghe thử giọng ${name}`} title="Nghe thử" onClick={() => listen(id)}>{heard === id ? <Pause className="size-4 fill-current" /> : <Play className="size-4 fill-current" />}</button>
            <button role="radio" aria-checked={v.name === id} className="min-w-0 flex-1 rounded-md px-1 py-1 text-left" onClick={() => set({ name: id })}><span className="block truncate text-sm font-medium">{name}</span><span className="block truncate text-xs text-mute first-letter:uppercase">{sex}</span></button>
          </div>))}</div></div>))}
        </div>
        {SLIDERS.map(([k, n, a, b, s, show, hint]) => (
          <label key={k} className="block text-sm"><span className="mb-1.5 flex justify-between font-medium">{n}<span className="text-mute tabular-nums">{show(v[k])}</span></span><input type="range" className="w-full accent-brand" min={a} max={b} step={s} value={v[k]} onChange={(e) => set({ [k]: +e.target.value }, `voice:${k}`)} />{hint && <span className="mt-1 block text-xs text-mute">{hint}</span>}</label>))}
        <div className="flex items-center justify-between gap-4 text-sm"><span>Vẫn hiện phụ đề Việt trên hình</span><Switch label="Vẫn hiện phụ đề Việt trên hình" checked={v.subs} disabled={locked} onChange={(subs) => set({ subs })} /></div>
        <button className="btn btn-soft w-full" onClick={onDefault}>Dùng giọng này cho video mới</button>
      </fieldset>
      {hard.length > 0 && (
        <div className="border-t border-ink-800 pt-4">
          <p className="mb-1 text-sm font-medium">{hard.length} câu bị đọc vội</p>
          <p className="mb-3 text-xs text-mute">Những chỗ này nhiều lời mà ít thời gian. Bấm vào câu để rút gọn, gộp với câu sau hoặc cho thuyết minh bỏ qua.</p>
          <ul className="max-h-72 space-y-1 overflow-y-auto">{hard.map(([s, speed]) => (
            <li key={s.id}><button className="flex w-full items-baseline gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-ink-800" onClick={() => onFix(s)}>
              <span className="shrink-0 text-xs text-mute tabular-nums">{clock(s.start)}</span><span className="min-w-0 flex-1 truncate">{s.vi}</span><Pace speed={speed} /></button></li>))}
          </ul>
        </div>)}
    </>}
  </>;
}

/** speed: 0 là câu không kịp đọc, undefined là đọc bình thường. */
export const Pace = ({ speed }) => (speed === 0 || speed >= FAST) && (
  <span className="shrink-0 rounded bg-logo/15 px-1.5 py-0.5 text-xs text-logo" title={speed ? "Phải đọc nhanh cho kịp hình" : "Chỗ này dày chữ quá nên thuyết minh phải bỏ câu này"}>{speed ? `đọc ×${speed.toFixed(1).replace(".", ",")}` : "không kịp đọc"}</span>
);
