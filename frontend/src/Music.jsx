import { useRef, useState } from "react";
import { Link, Upload } from "lucide-react";
import { api, upload } from "./api";
import { Choice, Slider, Spin, Switch, useToast } from "./ui";
import { useSample } from "./useSound";

export function MusicPanel({ p, tunes, onSettings, video, locked, change, flush, onDefault }) {
  const toast = useToast(), m = p.music, set = (o, tag) => change("music", (x) => ({ ...x, ...o }), tag);
  const [heard, listen, stop] = useSample(video);
  const [busy, setBusy] = useState("");
  const [link, setLink] = useState("");
  const file = useRef(null);
  const add = async (from, job) => {
    setBusy(from);
    try { const t = await job(); onSettings((s) => ({ ...s, tunes: [t, ...s.tunes] })); set({ on: true, track: t.id }); return true; }
    catch (e) { toast(e.message); } finally { setBusy(""); }
  };
  const remove = async (t) => {
    if (!confirm(`Xóa bản nhạc “${t.name}”?`)) return;
    stop();
    if (m.track === t.id) set({ track: tunes.find((x) => !x.mine).id });
    try { await flush(); onSettings(await api.del(`/api/music/${t.id}`)); } catch (e) { toast(e.message); }
  };
  return <>
    <div className="flex items-start justify-between gap-4">
      <div><p className="text-sm font-medium">Thêm nhạc nền</p><p className="mt-1 text-xs text-mute">Nhạc chạy suốt video, hết bài thì tự nối lại, đầu to dần và cuối nhỏ dần.</p></div>
      <Switch label="Thêm nhạc nền" checked={m.on} disabled={locked} onChange={(on) => set({ on })} />
    </div>
    <fieldset disabled={locked} className="space-y-5">
      {m.on && <>
        <div role="radiogroup" aria-label="Nhạc nền" className="grid grid-cols-2 gap-2">{tunes.map((t) => (
          <Choice key={t.id} on={m.track === t.id} name={t.name} note={t.note} what={`bản ${t.name}`} heard={heard === t.id} onListen={() => listen(t.id, `/api/music/${t.id}`)}
            onPick={() => set({ track: t.id })} onRemove={t.mine ? () => remove(t) : null} />))}
        </div>
        <div className="space-y-2">
          <button className="btn btn-soft w-full" disabled={!!busy} onClick={() => file.current.click()}>{busy === "file" ? <Spin /> : <Upload className="size-4" />} Thêm nhạc từ máy</button>
          <input ref={file} type="file" accept="audio/*,video/*" multiple hidden onChange={async (e) => { const files = [...e.target.files]; e.target.value = ""; for (const f of files) await add("file", () => upload(f, () => {}, "/api/music").done); }} />
          <form className="flex gap-2" onSubmit={async (e) => { e.preventDefault(); if (await add("link", () => api.post("/api/music/link", { text: link }))) setLink(""); }}>
            <label className="relative flex-1"><span className="sr-only">Link nhạc</span><Link className="pointer-events-none absolute top-3 left-3 size-4 text-mute" />
              <input data-own-undo className="field h-10 pl-9" value={link} onChange={(e) => setLink(e.target.value)} placeholder="Dán link nhạc, hoặc video có nhạc hay" /></label>
            <button className="btn btn-soft" disabled={!link.trim() || !!busy}>{busy === "link" && <Spin />} Thêm</button>
          </form>
          <p className="text-xs text-mute">Các bản có sẵn được tác giả cho dùng tự do, kể cả video kiếm tiền. Nhạc bạn tự thêm mà có bản quyền thì TikTok, YouTube có thể tắt tiếng hoặc chặn video.</p>
        </div>
        <Slider label="Độ to nhạc" show={`${Math.round(m.volume * 100)}%`} min={0} max={1} step={0.01} value={m.volume} onChange={(volume) => set({ volume }, "music:volume")} hint="100% là to ngang giọng đọc. Để khoảng 10 tới 30% thì có không khí mà không át lời." />
      </>}
      <Slider label="Tiếng gốc của video" show={m.source ? `${Math.round(m.source * 100)}%` : "Tắt hẳn"} min={0} max={1} step={0.05} value={m.source} onChange={(source) => set({ source }, "music:source")}
        hint="Video gốc đã có nhạc hay giọng kể thì kéo về 0, chỉ còn giọng đọc và nhạc mới." />
      {m.on && <button className="btn btn-soft w-full" onClick={onDefault}>Dùng nhạc này cho video mới</button>}
    </fieldset>
  </>;
}
