import { useRef, useState } from "react";
import { Highlighter, ScanLine, Sparkles } from "lucide-react";
import { api } from "./api";
import { heightOf } from "./canvas";
import { Slider, Spin, Switch, useToast } from "./ui";

const LOOKS = [
  ["Vàng, nhấn trắng", { color: "#ffe600", accent: "#ffffff", edge: "#000000", box: "none" }],
  ["Trắng, nhấn vàng", { color: "#ffffff", accent: "#ffe600", edge: "#000000", box: "none" }],
  ["Trắng viền đỏ", { color: "#ffffff", accent: "#ffe600", edge: "#c8102e", box: "none" }],
  ["Ô trắng bo góc", { color: "#111111", accent: "#e5003a", edge: "#ffffff", box: "hug" }],
  ["Dải vàng", { color: "#111111", accent: "#c8102e", edge: "#ffdd00", box: "band" }],
  ["Dải đỏ", { color: "#ffffff", accent: "#ffe600", edge: "#c8102e", box: "band" }],
];
const FONTS = [["montserrat", "Hiện đại", "Montserrat"], ["anton", "Cao gọn", "Anton"], ["baloo", "Tròn trịa", "Baloo 2"], ["bangers", "Truyện tranh", "Bangers"]];
const num = (v) => String(Math.round(v * 10) / 10).replace(".", ",");

/** Hai hay ba lựa chọn nằm liền nhau. */
const Pick = ({ label, value, options, onChange }) => (
  <div role="radiogroup" aria-label={label} className="flex rounded-lg bg-ink-850 p-1 text-sm">{options.map(([k, name]) => (
    <button key={k} role="radio" aria-checked={value === k} onClick={() => onChange(k)} className={`h-8 flex-1 rounded-md font-medium ${value === k ? "bg-ink-600 text-paper" : "text-mute hover:text-paper"}`}>{name}</button>))}
  </div>
);

export function CanvasPanel({ p, url, locked, ready, openSettings, change, flush, onDefault }) {
  const toast = useToast(), c = p.canvas, area = useRef(null);
  const [ideas, setIdeas] = useState([]), [busy, setBusy] = useState("");
  const set = (o, tag) => change("canvas", (x) => ({ ...x, ...o }), tag);
  const ask = async (name, job) => { setBusy(name); try { await job(); } catch (e) { toast(e.message); } finally { setBusy(""); } };
  const trim = (told) => ask("bars", async () => {
    const b = await api.get(`${url}/bars`);
    if (b.cut_top || b.cut_bottom) set(b, "canvas:on");
    else if (told) toast("Video này không có sẵn dải đen", "ok");
  });
  const turn = (on) => { set({ on }, "canvas:on"); if (on && !c.cut_top && !c.cut_bottom) trim(false); };
  const suggest = () => (ready ? ask("ideas", async () => { await flush(); setIdeas((await api.post(`${url}/titles`)).titles); }) : openSettings());
  const mark = () => { // tô màu nhấn cho chỗ đang bôi đen, bấm lần nữa thì bỏ
    const { selectionStart: a, selectionEnd: b } = area.current, t = c.text, s = t.slice(a, b), had = t[a - 1] === "*" && t[b] === "*";
    if (!s.trim() || s.includes("\n")) return toast("Hãy bôi đen vài chữ trên cùng một dòng của tiêu đề rồi bấm lại");
    const inner = s.replaceAll("*", ""), next = had ? t.slice(0, a - 1) + inner + t.slice(b + 1) : `${t.slice(0, a)}*${inner}*${t.slice(b)}`, at = had ? a - 1 : a + 1;
    set({ text: next });
    requestAnimationFrame(() => { area.current?.focus(); area.current?.setSelectionRange(at, at + inner.length); });
  };
  return <>
    <div className="flex items-start justify-between gap-4">
      <div><p className="text-sm font-medium">Đặt video vào khung dọc có tiêu đề</p><p className="mt-1 text-xs text-mute">Khung 9:16 đúng cỡ TikTok (1080×1920). Tiêu đề nằm ngoài hình, không che phim.</p></div>
      <Switch label="Đặt video vào khung dọc có tiêu đề" checked={c.on} disabled={locked} onChange={turn} />
    </div>
    {c.on && <fieldset disabled={locked} className="space-y-5">
      <div>
        <label className="mb-1.5 block text-sm font-medium" htmlFor="tieu-de">Tiêu đề</label>
        <textarea id="tieu-de" ref={area} className="field field-sizing-content min-h-20 resize-none" maxLength={300} value={c.text} placeholder="Ví dụ: Ông lão *khó tính nhất* phố" onChange={(e) => set({ text: e.target.value }, "canvas:text")} />
        <div className="mt-2 flex flex-wrap gap-2">
          <button className="btn btn-soft flex-1" disabled={busy === "ideas"} onClick={suggest}>{busy === "ideas" ? <Spin /> : <Sparkles className="size-4" />} {busy === "ideas" ? "AI đang nghĩ" : ideas.length ? "Gợi ý khác" : "AI viết tiêu đề"}</button>
          <button className="btn btn-soft flex-1" onClick={mark}><Highlighter className="size-4" /> Tô màu nhấn</button>
        </div>
        {ideas.length > 0 && <ul aria-label="Tiêu đề AI gợi ý" className="mt-2 space-y-1">{ideas.map((t) => (
          <li key={t}><button aria-pressed={c.text === t} className={`w-full rounded-lg px-3 py-2 text-left text-sm ${c.text === t ? "bg-ink-700" : "bg-ink-850 hover:bg-ink-800"}`} onClick={() => set({ text: t })}>{t.split("*").map((s, i) => (i % 2 ? <b key={i} className="text-brand-hi">{s}</b> : s))}</button></li>))}
        </ul>}
        <p className="mt-2 text-xs text-mute">Chữ nằm giữa hai dấu * sẽ có màu nhấn. Kéo tiêu đề ngay trên hình để đưa lên xuống.</p>
      </div>
      <div className="grid grid-cols-3 gap-2">{LOOKS.map(([name, o]) => {
        const on = Object.entries(o).every(([k, v]) => c[k] === v), bare = o.box === "none";
        return (
          <button key={name} aria-pressed={on} onClick={() => set(o)} className={`overflow-hidden rounded-xl bg-ink-600 pt-3 pb-2 ring-2 transition ${on ? "ring-brand" : "ring-transparent hover:ring-ink-600"}`}>
            <span className={`mx-auto block text-[.95rem] leading-7 ${o.box === "hug" ? "w-fit rounded-md px-2" : ""}`} style={{ fontFamily: "Montserrat", fontWeight: 800, color: o.color, ...(bare ? { WebkitTextStroke: `4px ${o.edge}`, paintOrder: "stroke fill" } : { background: o.edge }) }}>Tiêu <span style={{ color: o.accent }}>đề</span></span>
            <span className="mt-1.5 block text-xs">{name}</span>
          </button>);
      })}</div>
      <div role="radiogroup" aria-label="Phông chữ" className="grid grid-cols-2 gap-2">{FONTS.map(([k, name, family]) => (
        <button key={k} role="radio" aria-checked={c.font === k} onClick={() => set({ font: k })} className={`rounded-xl px-2 py-1.5 ring-1 transition ${c.font === k ? "bg-ink-800 ring-brand" : "bg-ink-850 ring-ink-800 hover:ring-ink-600"}`}><span className="block text-lg leading-8" style={{ fontFamily: family, fontWeight: family === "Montserrat" || family === "Baloo 2" ? 800 : 400 }}>{name}</span></button>))}
      </div>
      <Slider label="Cỡ chữ" show={num(c.size)} min={3} max={16} step={0.2} value={c.size} onChange={(size) => set({ size }, "canvas:size")} />
      <Slider label="Vị trí tiêu đề" show={c.pos === 100 ? "Sát hình" : c.pos === 0 ? "Sát mép trên" : `${Math.round(c.pos)}%`} min={0} max={100} step={1} value={c.pos} onChange={(pos) => set({ pos }, "canvas:pos")} />
      <div className="grid grid-cols-3 gap-2">{[["color", "Chữ"], ["accent", "Nhấn"], ["edge", c.box === "none" ? "Viền" : "Nền chữ"]].map(([k, n]) => (
        <label key={k} className="flex items-center gap-2 rounded-lg bg-ink-850 p-2 text-sm"><input type="color" className="h-7 w-8 shrink-0 rounded bg-transparent" value={c[k]} onChange={(e) => set({ [k]: e.target.value }, `canvas:${k}`)} />{n}</label>))}
      </div>

      <div className="space-y-5 border-t border-ink-800 pt-5">
        <div><p className="mb-1.5 text-sm font-medium">Nền quanh hình</p>
          <div className="flex items-center gap-2"><div className="flex-1"><Pick label="Nền quanh hình" value={c.back === "blur" ? "blur" : "color"} options={[["blur", "Làm mờ từ phim"], ["color", "Một màu"]]} onChange={(k) => set({ back: k === "blur" ? "blur" : "#000000" })} /></div>
            {c.back !== "blur" && <input type="color" aria-label="Màu nền" className="h-10 w-12 rounded bg-transparent" value={c.back} onChange={(e) => set({ back: e.target.value }, "canvas:back")} />}</div></div>
        <div><p className="mb-1.5 text-sm font-medium">Phụ đề Việt</p>
          <Pick label="Phụ đề Việt nằm ở đâu" value={c.subs} options={[["in", "Trong hình"], ["below", "Dưới hình"]]} onChange={(subs) => set({ subs })} /></div>
        <Slider label="Cỡ hình" show={`${Math.round(c.zoom)}%`} min={50} max={250} step={1} value={c.zoom} onChange={(zoom) => set({ zoom }, "canvas:zoom")} hint="Trên 100% thì hình to hơn, hai bên bị cắt bớt." />
        <Slider label="Vị trí hình từ trên xuống" show={`${Math.round(heightOf(c, p.info.width, p.info.height))}%`} min={0} max={100} step={1} value={heightOf(c, p.info.width, p.info.height)} onChange={(y) => set({ y }, "canvas:y")} />
        <div className="space-y-3">
          <Slider label="Cắt bớt phía trên hình gốc" show={`${num(c.cut_top)}%`} min={0} max={45} step={0.1} value={c.cut_top} onChange={(v) => set({ cut_top: v }, "canvas:cut_top")} />
          <Slider label="Cắt bớt phía dưới hình gốc" show={`${num(c.cut_bottom)}%`} min={0} max={45} step={0.1} value={c.cut_bottom} onChange={(v) => set({ cut_bottom: v }, "canvas:cut_bottom")} hint="Để bỏ dải đen, hoặc tiêu đề tiếng Trung có sẵn trong video." />
          <button className="btn btn-soft w-full" disabled={busy === "bars"} onClick={() => trim(true)}>{busy === "bars" ? <Spin /> : <ScanLine className="size-4" />} Tự tìm và cắt dải đen</button>
        </div>
      </div>
      <button className="btn btn-soft w-full" onClick={onDefault}>Dùng khung này cho video mới</button>
    </fieldset>}
  </>;
}
