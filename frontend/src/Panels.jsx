import { useRef } from "react";
import { FileUp, Languages, Plus, RotateCcw, ScanSearch, Scissors, Trash2, X } from "lucide-react";
import { clock, nextId } from "./api";
import { boxesAt, firstTime } from "./Stage";
import { Field, Switch, TimeInput } from "./ui";

// ---------- vùng che ----------

export function CoverPanel({ p, time, locked, sel, onSel, seek, change }) {
  const d = p.info.duration;
  const set = (r, tag) => change("regions", (l) => l.map((x) => (x.id === r.id ? r : x)), tag);
  const pick = (r) => { onSel(r.id); if (!boxesAt(r, time).length) seek(Math.min(d, firstTime(r) + 0.3)); };
  const here = () => [Math.min(time, Math.max(0, d - 1)), Math.min(d, time + 5)].map((v) => +v.toFixed(3));
  const span = (r, v) => set({ ...r, span: v, ranges: v === "ranges" && !r.ranges?.length ? [here()] : r.ranges });
  const ranges = (r, l) => set({ ...r, ranges: l.length ? l.sort((a, b) => a[0] - b[0]) : null, span: l.length ? r.span : "all" });
  return <>
    <p className="text-sm text-mute">Kéo khung ngay trên video để chỉnh. Muốn biết chính xác lúc xuất ra thế nào, bấm “Xem khung thật”.</p>
    <ul className="space-y-2">{p.regions.map((r) => (
      <li key={r.id} onPointerDownCapture={() => onSel(r.id)} onClick={() => pick(r)} className={`rounded-xl p-3 ring-1 ${sel === r.id ? "bg-ink-800 ring-brand/60" : "bg-ink-850 ring-ink-800 hover:ring-ink-600"}`}>
        <div className="flex items-center gap-2">
          <span className={`size-2.5 shrink-0 rounded-sm ${r.kind === "subtitle" ? "bg-sub" : "bg-logo"}`} />
          <button className="min-w-0 flex-1 truncate text-left text-sm font-medium">{r.label || "Khung che"}</button>
          <span onClick={(e) => e.stopPropagation()} className="flex items-center gap-2">
            <Switch label={`Bật khung ${r.label}`} checked={r.enabled} disabled={locked} onChange={(v) => set({ ...r, enabled: v })} />
            <button className="icon-btn size-7" aria-label={`Xóa khung ${r.label}`} disabled={locked} onClick={() => change("regions", (l) => l.filter((x) => x.id !== r.id))}><Trash2 className="size-3.5" /></button>
          </span>
        </div>
        <div className="mt-2 grid grid-cols-2 gap-2" onClick={(e) => e.stopPropagation()}>
          <select aria-label="Cách che" className="field h-9 py-0" value={r.mode} disabled={locked} onChange={(e) => set({ ...r, mode: e.target.value })}>
            <option value="blur">Lấp bằng màu nền</option><option value="delogo">Kéo màu từ viền vào</option><option value="box">Ô đen</option>
          </select>
          <select aria-label="Che lúc nào" className="field h-9 py-0" value={r.span} disabled={locked} onChange={(e) => span(r, e.target.value)}>
            {r.fit && <option value="fit">Ôm sát từng câu</option>}
            <option value="ranges">{r.kind === "subtitle" ? "Cả dải, lúc có chữ" : "Trong khoảng thời gian"}</option>
            <option value="all">{r.kind === "subtitle" ? "Cả dải, suốt video" : "Suốt video"}</option>
          </select>
        </div>
        {r.span === "ranges" && r.kind !== "subtitle" && r.ranges && (
          <div className="mt-2 max-h-44 overflow-y-auto rounded-lg bg-ink-900 p-2" onClick={(e) => e.stopPropagation()}>
            {r.ranges.map(([a, b], i) => (
              <div key={i} className="flex items-center gap-1 text-xs text-mute">
                <TimeInput label="Che từ" disabled={locked} value={a} onCommit={(v) => v < b && ranges(r, r.ranges.map((x, j) => (j === i ? [v, b] : x)))} />đến
                <TimeInput label="Che đến" disabled={locked} value={b} onCommit={(v) => v > a && ranges(r, r.ranges.map((x, j) => (j === i ? [a, Math.min(v, d)] : x)))} />
                <button className="icon-btn ml-auto size-6" aria-label="Bỏ khoảng này" disabled={locked} onClick={() => ranges(r, r.ranges.filter((_, j) => j !== i))}><X className="size-3" /></button>
              </div>))}
            <button className="mt-1 px-1 text-xs font-medium text-brand-hi hover:underline disabled:opacity-45" disabled={locked} onClick={() => ranges(r, [...r.ranges, here()])}>Thêm khoảng ở chỗ đang xem</button>
          </div>)}
      </li>))}
    </ul>
    {!p.regions.length && <p className="rounded-xl bg-ink-850 p-6 text-center text-sm text-mute">Chưa có khung che nào.</p>}
    <button className="btn btn-soft w-full" disabled={locked} onClick={() => { const id = nextId(p.regions); change("regions", (l) => [...l, { id, kind: "manual", label: `Khung ${id}`, x: 0.4, y: 0.42, w: 0.2, h: 0.12, mode: "blur", enabled: true, dark: false, span: "all", ranges: null, fit: null }]); onSel(id); }}><Plus className="size-4" /> Thêm khung che</button>
  </>;
}

// ---------- kiểu chữ ----------

const LOOKS = [
  ["Trắng viền đen", { color: "#ffffff", outline_color: "#000000", outline: 3, box: false }],
  ["Vàng viền đen", { color: "#ffe14d", outline_color: "#000000", outline: 3, box: false }],
  ["Trắng nền đen", { color: "#ffffff", outline_color: "#000000", outline: 3, box: true }],
  ["Đen nền vàng", { color: "#111111", outline_color: "#ffe14d", outline: 3, box: true }],
];
const SLIDERS = [["size", "Cỡ chữ", 2.5, 10, 0.1, "%"], ["outline", "Độ dày viền", 0, 10, 0.5, ""], ["y", "Vị trí từ trên xuống", 10, 100, 0.5, "%"]];

export function StylePanel({ p, locked, change, onDefault }) {
  const st = p.style, set = (o, tag) => change("style", (s) => ({ ...s, ...o }), tag);
  return (
    <fieldset disabled={locked} className="space-y-5">
      <div className="grid grid-cols-2 gap-2">{LOOKS.map(([name, o]) => {
        const on = Object.entries(o).every(([k, v]) => k === "outline" || st[k] === v);
        return (
          <button key={name} aria-pressed={on} onClick={() => set(o)} className={`rounded-xl bg-ink-600 px-2 pt-3 pb-2 ring-2 transition ${on ? "ring-brand" : "ring-transparent hover:ring-ink-600"}`}>
            <span className="text-lg font-bold" style={o.box ? { color: o.color, background: `${o.outline_color}bf`, padding: "0 .35em" } : { color: o.color, WebkitTextStroke: `4px ${o.outline_color}`, paintOrder: "stroke fill" }}>Chữ mẫu</span>
            <span className="mt-1.5 block text-xs">{name}</span>
          </button>);
      })}</div>
      {SLIDERS.map(([k, n, a, b, s, u]) => (
        <label key={k} className="block text-sm"><span className="mb-1.5 flex justify-between font-medium">{n}<span className="text-mute tabular-nums">{String(st[k]).replace(".", ",")}{u}</span></span><input type="range" className="w-full accent-brand" min={a} max={b} step={s} value={st[k]} onChange={(e) => set({ [k]: +e.target.value }, `style:${k}`)} /></label>))}
      <div className="grid grid-cols-2 gap-3">
        {[["color", "Màu chữ"], ["outline_color", st.box ? "Màu nền" : "Màu viền"]].map(([k, n]) => <label key={k} className="flex items-center gap-3 rounded-lg bg-ink-850 p-2.5 text-sm"><input type="color" className="h-8 w-10 rounded bg-transparent" value={st[k]} onChange={(e) => set({ [k]: e.target.value }, `style:${k}`)} />{n}</label>)}
      </div>
      <div className="flex items-center justify-between text-sm"><span>Chữ đậm</span><Switch label="Chữ đậm" checked={st.bold} disabled={locked} onChange={(v) => set({ bold: v })} /></div>
      <div className="flex items-center justify-between text-sm"><span>Nền sau chữ thay cho viền</span><Switch label="Nền sau chữ" checked={st.box} disabled={locked} onChange={(v) => set({ box: v })} /></div>
      <button className="btn btn-soft w-full" onClick={onDefault}>Dùng kiểu này cho video mới</button>
    </fieldset>
  );
}

// ---------- cắt ----------

export function CutPanel({ p, time, locked, mark, setMark, seek, change }) {
  const a0 = Math.min(mark ?? 0, time), b0 = Math.max(mark ?? 0, time);
  return <>
    <p className="text-sm text-mute">Đưa vạch tới chỗ muốn bỏ, đánh dấu đầu rồi đánh dấu cuối. Phụ đề tự dời theo; video gốc không bị thay đổi.</p>
    {mark == null ? <button className="btn btn-soft w-full" disabled={locked} onClick={() => setMark(time)}><Scissors className="size-4" /> Đánh dấu đầu đoạn bỏ tại {clock(time, true)}</button> : (
      <div className="flex gap-2"><button className="btn btn-main flex-1" disabled={locked || b0 - a0 < 0.1} onClick={() => { change("cuts", (l) => [...l, [a0, b0]].sort((a, b) => a[0] - b[0])); setMark(null); }}>Bỏ {clock(a0, true)} đến {clock(b0, true)}</button><button className="btn btn-ghost px-3" aria-label="Hủy đánh dấu" onClick={() => setMark(null)}><X className="size-4" /></button></div>)}
    <ul className="space-y-2">{p.cuts.map(([a, b], i) => <li key={i} className="flex items-center gap-3 rounded-xl bg-ink-850 p-3 text-sm"><button className="flex-1 text-left tabular-nums hover:text-brand-hi" onClick={() => seek(a)}>{clock(a, true)} đến {clock(b, true)}</button><span className="text-mute">{(b - a).toFixed(1).replace(".", ",")} giây</span><button className="icon-btn size-7" aria-label="Giữ lại đoạn này" title="Giữ lại đoạn này" disabled={locked} onClick={() => change("cuts", (l) => l.filter((_, j) => j !== i))}><RotateCcw className="size-3.5" /></button></li>)}</ul>
  </>;
}

// ---------- bối cảnh, nhận diện lại ----------

export function ContextPanel({ p, locked, change, translate, job, onSrt }) {
  const file = useRef(null), ctx = p.context;
  const set = (k) => (e) => change("context", (c) => ({ summary: "", glossary: "", ...c, [k]: e.target.value }), `ctx:${k}`);
  const again = (source) => confirm("Phụ đề, bản dịch và khung che hiện tại sẽ bị thay thế. Tiếp tục?") && job("analyze", { source });
  return <>
    <Field label="Bối cảnh và cách xưng hô" hint="LLM tự viết ở lần dịch đầu. Sửa lại nếu nhân vật bị gọi sai, rồi dịch lại."><textarea className="field min-h-28" disabled={locked} value={ctx.summary || ""} onChange={set("summary")} /></Field>
    <Field label="Bảng tên riêng" hint="Mỗi dòng một mục, ví dụ: 李明 = Lý Minh"><textarea className="field min-h-40" disabled={locked} value={ctx.glossary || ""} onChange={set("glossary")} /></Field>
    <button className="btn btn-soft w-full" disabled={locked || !p.segments.length} onClick={() => confirm("Dịch lại toàn bộ sẽ ghi đè cả những câu bạn đã sửa. Tiếp tục?") && translate(p.segments.filter((s) => s.zh.trim()).map((s) => s.id))}><Languages className="size-4" /> Dịch lại toàn bộ</button>
    <div className="border-t border-ink-800 pt-4">
      <p className="mb-2 text-sm font-medium">Nhận diện lại từ đầu</p>
      <p className="mb-3 text-xs text-mute">Dùng khi phụ đề đọc sai nhiều. Phụ đề và khung che hiện tại sẽ bị thay thế.</p>
      <div className="grid gap-2">{[["auto", "Tự động (hình và tiếng)"], ["ocr", "Chỉ đọc chữ trên hình"], ["asr", "Chỉ nghe lời thoại"]].map(([k, n]) => <button key={k} className="btn btn-soft" disabled={locked} onClick={() => again(k)}><ScanSearch className="size-4" /> {n}</button>)}</div>
    </div>
    <div className="border-t border-ink-800 pt-4">
      <p className="mb-2 text-sm font-medium">Đã có sẵn phụ đề?</p>
      <p className="mb-3 text-xs text-mute">File .srt tiếng Trung thì app dịch tiếp, tiếng Việt thì dùng luôn. Khung che giữ nguyên.</p>
      <button className="btn btn-soft w-full" disabled={locked} onClick={() => file.current.click()}><FileUp className="size-4" /> Nạp file .srt</button>
      <input ref={file} type="file" accept=".srt" hidden onChange={(e) => { const f = e.target.files[0]; e.target.value = ""; if (f) onSrt(f); }} />
    </div>
  </>;
}
