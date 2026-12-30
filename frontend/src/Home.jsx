import { useEffect, useRef, useState } from "react";
import { Film, KeyRound, Link, Trash2, Upload } from "lucide-react";
import { api, bytes, clock, isBusy, remain, upload } from "./api";
import { Bar, Spin, Switch, useToast } from "./ui";

const state = (p) => {
  if (p.status === "running") return [[`${Math.round(p.progress * 100)}%`, p.stage === "render" ? "đang xuất video" : p.message, remain(p)].filter(Boolean).join(", "), "text-brand-hi"];
  if (p.status === "queued") return [p.message || "Đang chờ", "text-mute"];
  if (p.status === "error") return ["Bị lỗi, mở để xem và chạy lại", "text-brand-hi"];
  if (p.status === "cancelled") return ["Đã dừng, mở để chạy lại", "text-mute"];
  if (p.has_output) return p.stale ? ["Đã sửa sau lần xuất trước", "text-logo"] : ["Đã xuất video", "text-ok"];
  if (p.total && p.done === p.total) return [`Đã dịch ${p.total} câu, chưa xuất`, "text-ok"];
  if (p.total) return [`Còn ${p.total - p.done}/${p.total} câu chưa dịch`, "text-logo"];
  return ["Chưa có phụ đề", "text-mute"];
};

export default function Home({ settings, onSettings, openSettings }) {
  const toast = useToast();
  const [list, setList] = useState(null);
  const [ups, setUps] = useState([]);
  const [over, setOver] = useState(false);
  const input = useRef(null);
  const [link, setLink] = useState("");
  const [sending, setSending] = useState(false);
  const sendLink = async (e) => {
    e.preventDefault();
    setSending(true);
    try { const r = await api.post("/api/links", { text: link }); setLink(""); await load(); if (r.length > 1) toast(`Đã thêm ${r.length} video`, "ok"); }
    catch (err) { toast(err.message); } finally { setSending(false); }
  };

  const save = async (o) => { try { onSettings(await api.put("/api/settings", o)); } catch (e) { toast(e.message); } };
  const voice = (o) => save({ voice: { ...settings.voice, ...o } }), music = (o) => save({ music: { ...settings.music, ...o } }), canvas = (o) => save({ canvas: { ...settings.canvas, ...o } });

  const load = () => api.get("/api/projects").then(setList, (e) => toast(e.message));
  useEffect(() => { load(); const t = setInterval(() => { if (!document.hidden) api.get("/api/projects").then(setList, () => {}); }, 2000); return () => clearInterval(t); }, []);

  const running = list?.filter(isBusy).length;
  useEffect(() => { document.title = running ? `(${running}) Đang xử lý, Dịch Video` : "Dịch Video"; }, [running]);

  const send = async (files) => {
    for (const f of files) {
      const id = Math.random();
      const job = upload(f, (v) => setUps((l) => l.map((u) => (u.id === id ? { ...u, v } : u))));
      setUps((l) => [...l, { id, name: f.name, v: 0, abort: job.abort }]);
      try { await job.done; await load(); } catch (e) { toast(`${f.name}: ${e.message}`); }
      setUps((l) => l.filter((u) => u.id !== id));
    }
  };
  const remove = async (p) => {
    if (!confirm(`Xóa “${p.name}” cùng video, phụ đề và bản đã xuất?`)) return;
    try { await api.del(`/api/projects/${p.id}`); setList((l) => l.filter((x) => x.id !== p.id)); } catch (e) { toast(e.message); }
  };

  return (
    <main className="mx-auto max-w-6xl px-4 pt-10 pb-20 sm:px-6">
      <h1 className="max-w-2xl text-3xl leading-tight font-bold text-balance sm:text-4xl">Phụ đề Trung sang Việt, che luôn logo và chữ cũ</h1>
      <p className="mt-3 max-w-xl text-mute">Tải video lên, app tự đọc phụ đề, nghe lời thoại và tìm chỗ cần che. Bạn duyệt lại rồi xuất.</p>

      <div onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); send([...e.dataTransfer.files]); }}
        className={`mt-8 rounded-2xl border-2 border-dashed p-8 text-center transition sm:p-12 ${over ? "border-brand bg-brand/10" : "border-ink-700 bg-ink-900"}`}>
        <div className="flex flex-wrap justify-center gap-3">
          <button className="btn btn-main h-12 px-6 text-base" onClick={() => input.current.click()}><Upload className="size-5" /> Tải video lên</button>
          <button className="btn btn-soft h-12 px-6 text-base" onClick={openSettings}><KeyRound className="size-5" /> Cài đặt</button>
        </div>
        <form onSubmit={sendLink} className="mx-auto mt-5 flex max-w-2xl gap-2 max-sm:flex-col">
          <label className="relative flex-1"><span className="sr-only">Link video</span><Link className="pointer-events-none absolute top-3.5 left-3.5 size-4 text-mute" />
            <textarea rows={1} value={link} onChange={(e) => setLink(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (link.trim() && !sending) e.currentTarget.form.requestSubmit(); } }}
              placeholder="Dán link Bilibili, TikTok, YouTube, Weibo, Douyin..." className="field field-sizing-content max-h-40 min-h-11 resize-none py-2.5 pl-10 text-left" /></label>
          <button className="btn btn-soft h-11" disabled={!link.trim() || sending}>{sending && <Spin />} Tải từ link</button>
        </form>
        <p className="mt-3 text-sm text-mute">Dán được nhiều link hoặc nguyên đoạn chia sẻ. Hoặc kéo thả video vào đây. Nhận MP4, MOV, MKV, WEBM, AVI, FLV, TS.</p>
        {settings && <div className="mx-auto mt-5 w-fit space-y-3 text-left text-sm">
          <div className="flex min-h-9 flex-wrap items-center gap-3"><label className="flex cursor-pointer items-center gap-3"><Switch label="Đọc thuyết minh tiếng Việt" checked={settings.voice.on} onChange={(on) => voice({ on })} /> Đọc thuyết minh tiếng Việt</label>
            {settings.voice.on && <select aria-label="Giọng đọc" className="field h-9 w-auto max-w-72 py-0" value={settings.voice.name} onChange={(e) => voice({ name: e.target.value })}>{[["Đọc trên máy", (v) => !v.lab], ["ElevenLabs, tính vào gói của bạn", (v) => v.lab]].map(([label, own]) => settings.voices.some(own) && <optgroup key={label} label={label}>{settings.voices.filter(own).map((v) => <option key={v.id} value={v.id}>{v.name}{v.sex && ` (${v.sex})`}</option>)}</optgroup>)}
              {!settings.voices.some((v) => v.id === settings.voice.name) && <option value={settings.voice.name}>Giọng ElevenLabs không còn dùng được</option>}</select>}</div>
          {settings.tunes && <div className="flex min-h-9 flex-wrap items-center gap-3"><label className="flex cursor-pointer items-center gap-3"><Switch label="Thêm nhạc nền" checked={settings.music.on} onChange={(on) => music({ on })} /> Thêm nhạc nền</label>
            {settings.music.on && <select aria-label="Nhạc nền" className="field h-9 w-auto max-w-60 py-0" value={settings.music.track} onChange={(e) => music({ track: e.target.value })}>{settings.tunes.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.note})</option>)}</select>}</div>}
          {settings.canvas && <label className="flex min-h-9 cursor-pointer items-center gap-3"><Switch label="Đặt vào khung dọc TikTok có tiêu đề" checked={settings.canvas.on} onChange={(on) => canvas({ on })} /> Đặt vào khung dọc TikTok, AI viết tiêu đề phía trên hình</label>}
          <label className="flex min-h-9 cursor-pointer items-center gap-3"><Switch label="Dịch xong thì xuất video luôn" checked={settings.auto_render} onChange={(v) => save({ auto_render: v })} /> Dịch xong thì xuất video luôn, không cần duyệt</label>
        </div>}
        {settings && !settings.ready && <p className="mx-auto mt-4 max-w-md rounded-lg bg-logo/10 px-3 py-2 text-sm text-logo">Chưa có LLM để dịch: hãy đăng nhập gói Claude hoặc ChatGPT, hoặc nhập API key. App vẫn nhận diện được phụ đề và logo.</p>}
        <input ref={input} type="file" accept="video/*,.mkv,.flv,.ts" multiple hidden onChange={(e) => { send([...e.target.files]); e.target.value = ""; }} />
      </div>

      {ups.map((u) => (
        <div key={u.id} className="mt-3 rounded-xl bg-ink-850 p-4">
          <div className="mb-2 flex items-center gap-3 text-sm"><span className="min-w-0 flex-1 truncate">{u.name}</span><span className="text-mute tabular-nums">{u.v >= 1 ? "Đang kiểm tra video" : `${Math.round(u.v * 100)}%`}</span><button className="text-mute hover:text-paper" onClick={u.abort}>Hủy</button></div>
          <Bar value={u.v} />
        </div>
      ))}

      {list?.length > 0 && <div className="mt-12 mb-4 flex items-baseline justify-between gap-4"><h2 className="text-lg font-semibold">Video của bạn</h2><span className="text-sm text-mute">Đang chiếm {bytes(list.reduce((n, p) => n + p.size, 0))}</span></div>}
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {list?.map((p) => {
          const [text, tone] = state(p);
          return (
            <li key={p.id} className="group relative overflow-hidden rounded-xl bg-ink-900 ring-1 ring-ink-800 transition hover:ring-ink-600">
              <a href={`#/p/${p.id}`} className="block">
                <div className="relative aspect-video bg-black">
                  <Film className="absolute inset-0 m-auto size-8 text-ink-700" />
                  <img key={p.info.duration ? "có" : "chưa"} src={`/api/projects/${p.id}/thumb`} alt="" className="absolute inset-0 size-full object-contain" onError={(e) => { e.target.style.visibility = "hidden"; }} />
                  {p.info.duration > 0 && <span className="absolute right-2 bottom-2 rounded bg-black/80 px-1.5 py-0.5 text-xs tabular-nums">{clock(p.info.duration)}</span>}
                </div>
                {isBusy(p) && <Bar value={p.progress} />}
                <div className="p-4 pr-12"><h3 className="truncate font-semibold" title={p.name}>{p.name}</h3><p className={`mt-1 truncate text-sm ${tone}`} title={text}>{text}</p></div>
              </a>
              <button className="icon-btn absolute right-3 bottom-5" aria-label={`Xóa ${p.name}`} disabled={isBusy(p)} onClick={() => remove(p)}><Trash2 className="size-4" /></button>
            </li>
          );
        })}
      </ul>
    </main>
  );
}
