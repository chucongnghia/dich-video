import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Captions, ChevronDown, Crop, Download, Eye, Gauge, KeyRound, Languages, Maximize, MicVocal, Monitor, Music, PanelTop, Pause, Play, Redo2, RotateCcw, Scissors, Smartphone, SplitSquareHorizontal, TriangleAlert, Type, Undo2, Volume2, VolumeX } from "lucide-react";
import { api, clamp, clock, keepSpots, nextId, readSrt, times } from "./api";
import { JobBar, Modal, Spin, useToast } from "./ui";
import { Stage, Timeline } from "./Stage";
import { ContextPanel, CoverPanel, CutPanel, StylePanel } from "./Panels";
import Subtitles from "./Subtitles";
import { VoicePanel } from "./Voice";
import { MusicPanel } from "./Music";
import { CanvasPanel } from "./Title";
import { spoken } from "./lettering";
import { useProject } from "./useProject";
import { useSound } from "./useSound";

const TABS = [["subs", "Phụ đề", Captions], ["cover", "Vùng che", Crop], ["style", "Kiểu chữ", Type], ["canvas", "Tiêu đề", PanelTop], ["voice", "Thuyết minh", MicVocal], ["music", "Nhạc nền", Music], ["cut", "Cắt, tốc độ", Scissors], ["ctx", "Bối cảnh", Languages]];

export default function Editor({ pid, settings, onSettings, openSettings }) {
  const toast = useToast(), ready = settings?.ready;
  const [result, setResult] = useState(false);
  const { p, cur, url, gone, saved, locked, can, change, put, undo, redo, flush, job, cancel } = useProject(pid, toast, (_, exported) => exported && setResult(true));
  const [tab, setTab] = useState("subs");
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [raw, setRaw] = useState(false);
  const [view, setView] = useState(""); // xem như trên màn hình TikTok: "phone", "pc"
  const [sel, setSel] = useState(null);
  const [pick, setPick] = useState(null); // câu vừa bấm vào ngay trên hình
  const [mark, setMark] = useState(null);
  const [frame, setFrame] = useState(null);
  const video = useRef(null), stage = useRef(null);
  const loaded = !!p?.info.duration;
  const plan = useSound(p, url, video, muted, raw);

  useEffect(() => { document.title = !p ? "Dịch Video" : locked ? `${Math.round(p.progress * 100)}% ${p.name}` : p.name; }, [p?.name, p?.progress, locked]);
  useEffect(() => () => { document.title = "Dịch Video"; }, []);

  // ---------- phát video ----------
  const head = p?.cuts.find(([a, b]) => a < 0.01 && b < 0.3)?.[1] ?? 0; // vài khung hình đầu là ảnh bìa, bản xuất không có
  const seek = useCallback((t) => { t = t < head ? head + 0.001 : t; setTime(t); if (video.current) video.current.currentTime = t; }, [head]);
  useEffect(() => { if (loaded && head && video.current.currentTime < head) seek(0); }, [loaded, head, seek]);
  useEffect(() => { // cập nhật mượt khi đang phát
    if (!playing) return;
    let id; const f = () => { if (video.current) setTime(video.current.currentTime); id = requestAnimationFrame(f); };
    id = requestAnimationFrame(f); return () => cancelAnimationFrame(id);
  }, [playing]);
  const toggle = useCallback(() => { const v = video.current; if (v) v.paused ? v.play().catch(() => toast("Trình duyệt không phát được video này")) : v.pause(); }, [toast]);
  useEffect(() => {
    const v = video.current; if (!v) return;
    const a = () => setPlaying(true), b = () => setPlaying(false);
    v.addEventListener("play", a); v.addEventListener("pause", b);
    return () => { v.removeEventListener("play", a); v.removeEventListener("pause", b); };
  }, [loaded]);
  useEffect(() => {
    const k = (e) => {
      const at = (q) => e.target.closest?.(q), key = e.key.toLowerCase();
      if (e.ctrlKey || e.metaKey) {
        if (key === "s") { e.preventDefault(); flush().catch((x) => toast(x.message)); }
        if ((key === "z" || key === "y") && !at("[data-own-undo],dialog")) { e.preventDefault(); key === "y" || e.shiftKey ? redo() : undo(); }
        return;
      }
      if (e.altKey || at("input,textarea,select,button,summary,dialog,[role=button]") || !video.current) return;
      if (e.code === "Space") { e.preventDefault(); toggle(); }
      const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (d) { e.preventDefault(); seek(clamp(video.current.currentTime + d, 0, cur.current.info.duration)); }
    };
    addEventListener("keydown", k);
    return () => removeEventListener("keydown", k);
  }, [flush, undo, redo, toggle, seek, toast, cur]);

  // ---------- phụ đề ----------
  const translate = useCallback((ids = null) => (ready ? job("translate", { ids }) : openSettings()), [ready, job, openSettings]);
  const act = useMemo(() => {
    const set = (f, tag) => change("segments", f, tag), now = () => video.current?.currentTime ?? 0;
    return {
      play: (s) => { seek(s.start + 0.01); video.current?.play(); },
      focus: (s) => { const t = now(); if (video.current?.paused && !(t >= s.start && t < s.end)) seek(s.start + 0.01); },
      show: (tag) => { video.current?.pause(); setPick(tag.ids[0]); seek(tag.start + 0.01); },
      text: (s, k, v) => set((l) => l.map((x) => (x.id === s.id ? { ...x, [k]: v } : x)), `${k}:${s.id}`),
      time: (s, a, b) => {
        b = Math.min(b, cur.current.info.duration);
        if (b <= a) return toast("Thời gian kết thúc phải sau thời gian bắt đầu");
        if (a !== s.start || b !== s.end) set((l) => l.map((x) => (x.id === s.id ? { ...x, start: a, end: b } : x)).sort((x, y) => x.start - y.start));
      },
      remove: (s) => set((l) => l.filter((x) => x.id !== s.id)),
      translate: (s) => translate([s.id]),
      mute: (s) => set((l) => l.map((x) => (x.id === s.id ? { ...x, mute: !x.mute } : x))),
      tag: (tag, vi) => set((l) => l.map((x) => (tag.ids.includes(x.id) ? { ...x, vi } : x)), `tag:${tag.zh}`),
      untag: (tag) => set((l) => l.filter((x) => !tag.ids.includes(x.id))),
      spot: (id, o) => set((l) => l.map((x) => (x.id === id ? { ...x, spot: { ...x.spot, ...o } } : x)), o.at && `spot:${id}:${"size" in o}`),
      merge: (s) => set((l) => {
        const i = l.findIndex((x) => x.id === s.id), j = l.findIndex((x, n) => n > i && spoken(x)), a = l[i], b = l[j], join = (x, y, c) => [x, y].filter(Boolean).join(c);
        if (j < 0) return l;
        const spot = a.spot && { ...a.spot, cover: [...a.spot.cover, ...(b.spot?.cover || [])] }; // câu sau mất chỗ đứng riêng nhưng chữ gốc của nó vẫn phải che
        return l.filter((x) => x !== b).map((x) => (x === a ? { ...a, end: Math.max(a.end, b.end), zh: join(a.zh, b.zh, "，"), vi: join(a.vi, b.vi, " "), ...(spot && { spot }) } : x));
      }),
      split: (s) => set((l) => {
        const i = l.findIndex((x) => x.id === s.id), x = l[i], t = now();
        const at = t > x.start + 0.2 && t < x.end - 0.2 ? t : (x.start + x.end) / 2, f = (at - x.start) / (x.end - x.start);
        const words = x.vi.split(" "), c = Math.round(words.length * f), z = Math.round(x.zh.length * f);
        const rest = { ...x, id: nextId(l), start: at, zh: x.zh.slice(z), vi: words.slice(c).join(" "), ...(x.spot && { spot: { ...x.spot, cover: [] } }) }; // khung che ở lại với nửa đầu, vẫn che suốt cả câu cũ
        return [...l.slice(0, i), { ...x, end: at, zh: x.zh.slice(0, z), vi: words.slice(0, c).join(" ") }, rest, ...l.slice(i + 1)].sort((a, b) => a.start - b.start);
      }),
      add: () => set((l) => { const d = cur.current.info.duration, t = Math.min(now(), Math.max(0, d - 0.5)); return [...l, { id: nextId(l), start: t, end: Math.min(d, t + 2), zh: "", vi: "", src: "manual" }].sort((a, b) => a.start - b.start); }),
      replace: (f, n) => { set((l) => l.map((s) => { const vi = f(s.vi); return vi === s.vi ? s : { ...s, vi }; })); toast(`Đã thay ${n} chỗ`, "ok"); },
    };
  }, [change, seek, translate, toast, cur]);
  const onSrt = async (file) => {
    const list = await readSrt(file, p.info.duration).catch(() => []);
    if (!list.length) return toast("Không đọc được câu nào khớp với video trong file này");
    if (!p.segments.length || confirm(`Thay ${p.segments.filter(spoken).length} câu hiện tại bằng ${list.length} câu trong file?`)) { change("segments", keepSpots(p.segments, list)); setTab("subs"); toast(`Đã nạp ${list.length} câu`, "ok"); }
  };

  const showFrame = async () => {
    setFrame("wait");
    try {
      await flush();
      const r = await fetch(`${url}/frame?t=${time.toFixed(3)}`);
      if (!r.ok) throw new Error((await r.json()).detail);
      setFrame(URL.createObjectURL(await r.blob()));
    } catch (e) { setFrame(null); toast(e.message); }
  };
  const saveDefault = async (key, done, value = p[key]) => { try { onSettings(await api.put("/api/settings", { [key]: value })); toast(done, "ok"); } catch (e) { toast(e.message); } };

  if (gone) return <main className="grid min-h-dvh place-items-center p-6 text-center"><div><p className="mb-4">{gone}</p><a className="btn btn-main" href="#/">Về trang chính</a></div></main>;
  if (!p) return <main className="grid min-h-dvh place-items-center"><Spin className="size-6" /></main>;

  if (!loaded) return ( // video từ link chưa về tới máy
    <main className="mx-auto max-w-2xl px-4 pt-16">
      <a href="#/" className="btn btn-ghost mb-6 -ml-4"><ArrowLeft className="size-4" /> Về trang chính</a>
      <h1 className="mb-1 text-2xl font-bold break-words">{p.name}</h1>
      <a className="mb-6 block truncate text-sm text-mute hover:text-paper" href={p.info.url} target="_blank" rel="noreferrer">{p.info.url}</a>
      {locked ? <JobBar p={p} onCancel={cancel} /> : <>
        <p role="alert" className="mb-4 rounded-xl bg-brand/15 p-4 text-sm break-words text-brand-hi">{p.error || p.message || "Chưa tải được video"}</p>
        <div className="flex flex-wrap gap-2"><button className="btn btn-main" onClick={() => job("retry")}><RotateCcw className="size-4" /> Thử lại</button><button className="btn btn-soft" onClick={openSettings}>Mở cài đặt cookie</button></div></>}
    </main>
  );

  const todo = p.segments.filter((s) => s.zh.trim() && !s.vi.trim()).length;
  const showing = (s) => time >= s.start && time < s.end;
  const now = (p.segments.find((s) => s.id === pick && showing(s)) || p.segments.findLast((s) => spoken(s) && showing(s)))?.id;
  const editing = tab === "cover" && !locked && !raw && !view;
  const doRender = () => (!todo || confirm(`Còn ${todo} câu chưa dịch. Những câu đó sẽ không có phụ đề Việt trong video. Vẫn xuất?`)) && job("render");

  return (
    <div className="flex min-h-dvh flex-col lg:h-dvh">
      <header className="flex flex-wrap items-center gap-2 border-b border-ink-800 px-3 py-2.5 sm:px-4">
        <a href="#/" className="icon-btn" aria-label="Về trang chính"><ArrowLeft className="size-5" /></a>
        <input data-own-undo aria-label="Tên video" defaultValue={p.name} maxLength={200} onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== p.name) put("name", v); else e.target.value = p.name; }}
          className="min-w-0 flex-1 truncate rounded-md bg-transparent px-2 py-1 font-semibold hover:bg-ink-850 focus:bg-ink-850 focus:outline-none" />
        <button className={`text-xs ${saved === "bad" ? "text-brand-hi underline" : "pointer-events-none text-mute"}`} onClick={() => flush().catch((e) => toast(e.message))}>{{ ok: "Đã lưu", wait: "Chưa lưu", busy: "Đang lưu", bad: "Lưu lỗi, bấm để thử lại" }[saved]}</button>
        <span className="flex">
          <button className="icon-btn" aria-label="Hoàn tác" title="Hoàn tác (Ctrl+Z)" disabled={locked || !can.undo} onClick={undo}><Undo2 className="size-4" /></button>
          <button className="icon-btn" aria-label="Làm lại" title="Làm lại (Ctrl+Y)" disabled={locked || !can.redo} onClick={redo}><Redo2 className="size-4" /></button>
          <button className="icon-btn" aria-label="Cài đặt" title="Cài đặt" onClick={openSettings}><KeyRound className="size-4" /></button>
        </span>
        <div className="flex flex-wrap gap-2 max-sm:w-full max-sm:[&_.btn]:px-3 max-sm:[&>*]:grow">
        <button className="btn btn-soft" disabled={locked || !p.segments.length || (ready && !todo)} onClick={() => translate()}><Languages className="size-4" /> {!ready ? "Cài LLM để dịch" : todo && todo < p.segments.length ? `Dịch câu còn thiếu (${todo})` : todo || !p.segments.length ? "Dịch sang tiếng Việt" : "Đã dịch hết"}</button>
        {p.has_output && !locked && <button className="btn btn-ghost px-3" onClick={() => setResult(true)}><Play className="size-4" /> Xem bản đã xuất</button>}
        <details className="relative" onClick={(e) => e.target.closest("a") && e.currentTarget.removeAttribute("open")}>
          <summary className="btn btn-soft list-none"><Download className="size-4" /> Tải về <ChevronDown className="size-3.5" /></summary>
          <div className="absolute right-0 z-30 mt-1 w-64 max-sm:fixed max-sm:inset-x-3 max-sm:w-auto rounded-xl border border-ink-700 bg-ink-850 p-1 text-sm shadow-2xl [&>a]:block [&>a]:rounded-lg [&>a]:px-3 [&>a]:py-2 [&>a:hover]:bg-ink-700">
            {p.has_output ? <a href={`${url}/output?download=1`}>Video MP4{p.stale && <span className="block text-xs text-logo">Bản xuất trước khi bạn sửa</span>}</a> : <span className="block px-3 py-2 text-mute">Video MP4 (chưa xuất)</span>}
            {p.voice.on && p.voice_at > 0 && <a href={`${url}/voice.m4a`} download={`${p.name} - thuyết minh.m4a`}>Giọng thuyết minh (.m4a)</a>}
            <a href={`${url}/srt?lang=vi`} download>Phụ đề Việt (.srt)</a>
            <a href={`${url}/srt?lang=zh`} download>Phụ đề gốc (.srt)</a>
          </div>
        </details>
        <button className="btn btn-main" disabled={locked} onClick={doRender}>{p.stale ? "Xuất lại video" : "Xuất video"}</button>
        </div>
      </header>

      <div className="grid min-h-0 flex-1 lg:grid-cols-[minmax(0,1fr)_minmax(25rem,30rem)]">
        <section className="min-w-0 space-y-3 overflow-y-auto p-3 sm:p-4">
          {locked && <JobBar p={p} onCancel={cancel} />}
          {!locked && (p.error || p.status === "cancelled") && (
            <div role="alert" className={`flex flex-wrap items-center gap-3 rounded-xl p-3 text-sm ${p.error ? "bg-brand/15 text-brand-hi" : "bg-ink-850 text-mute"}`}>
              <TriangleAlert className="size-4 shrink-0" /><span className="min-w-0 flex-1 break-words">{p.error || "Bạn đã dừng giữa chừng."}</span>
              {p.can_retry && <button className="btn btn-soft h-8 px-3" onClick={() => job("retry")}><RotateCcw className="size-3.5" /> Chạy lại</button>}
            </div>)}
          <Stage p={p} frame={stage} video={video} time={time} onTime={setTime} editing={editing} view={view} sel={sel} onSel={setSel} raw={raw}
            pick={pick} onPick={setPick} onSpot={!editing && !locked && !view && tab !== "canvas" ? act.spot : undefined}
            onRegion={(r) => change("regions", (l) => l.map((x) => (x.id === r.id ? r : x)), `region:${r.id}`)}
            onCanvas={tab === "canvas" && !locked && !view ? (o, tag) => change("canvas", (x) => ({ ...x, ...o }), tag) : undefined} />
          <Timeline p={p} time={time} onSeek={seek} mark={mark} />
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn btn-soft w-10 px-0" aria-label={playing ? "Tạm dừng" : "Phát"} title="Phím cách" onClick={toggle}>{playing ? <Pause className="size-4 fill-current" /> : <Play className="size-4 fill-current" />}</button>
            <button className="btn btn-soft w-10 px-0" aria-label={muted ? "Bật tiếng" : "Tắt tiếng"} onClick={() => { video.current.muted = !muted; setMuted(!muted); }}>{muted ? <VolumeX className="size-4" /> : <Volume2 className="size-4" />}</button>
            <span className="text-sm text-mute tabular-nums">{clock(time)} / {clock(p.info.duration)}</span>
            {p.rate && <button className={`btn btn-ghost px-2 tabular-nums ${p.rate === 1 ? "" : "text-brand-hi"}`} title="Tốc độ video gốc, bấm để chỉnh" onClick={() => setTab("cut")}><Gauge className="size-4" /> {times(p.rate)}</button>}
            <span role="group" aria-label="Xem như trên TikTok" className="flex items-center rounded-lg bg-ink-850 p-1 text-sm">
              <span className="px-2 text-mute">TikTok</span>
              {[["phone", "Điện thoại", Smartphone], ["pc", "Máy tính", Monitor]].map(([k, name, Icon]) => <button key={k} aria-pressed={view === k} title={`Xem như trên TikTok bản ${name.toLowerCase()}`} onClick={() => setView(view === k ? "" : k)} className={`flex h-8 items-center gap-1.5 rounded-md px-2.5 font-medium ${view === k ? "bg-ink-600 text-paper" : "text-mute hover:text-paper"}`}><Icon className="size-4" /> {name}</button>)}
              {view && <button className="icon-btn" aria-label="Xem toàn màn hình" title="Xem toàn màn hình, bấm Esc để thoát" onClick={() => stage.current.requestFullscreen().catch(() => toast("Trình duyệt không cho mở toàn màn hình"))}><Maximize className="size-4" /></button>}
            </span>
            <span className="ml-auto flex flex-wrap gap-2">
              <button className={`btn btn-soft ${raw ? "text-brand-hi" : ""}`} aria-pressed={raw} onClick={() => setRaw(!raw)} title="Tạm bỏ khung che, phụ đề Việt, thuyết minh, nhạc và tốc độ để so với video gốc"><SplitSquareHorizontal className="size-4" /> Hình gốc</button>
              <button className="btn btn-soft" disabled={locked} onClick={showFrame} title="Dựng khung hình này đúng như khi xuất"><Eye className="size-4" /> Xem khung thật</button>
            </span>
          </div>
          {!locked && p.warnings.filter((w) => !(w.startsWith("Chưa viết được tiêu đề") && p.canvas?.text.trim())).map((w) => <p key={w} className="flex gap-2 rounded-xl bg-logo/10 p-3 text-sm text-logo"><TriangleAlert className="mt-0.5 size-4 shrink-0" />{w}</p>)}
        </section>

        <aside className="flex min-h-0 min-w-0 flex-col border-t border-ink-800 bg-ink-900 lg:border-t-0 lg:border-l">
          <div role="tablist" className="grid grid-cols-4 gap-1 border-b border-ink-800 p-1.5">
            {TABS.filter(([k]) => !["music", "canvas"].includes(k) || p[k]).map(([k, name, Icon]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => { setTab(k); if (k === "cover") setView(""); }} className={`flex min-w-0 items-center justify-center gap-1.5 rounded-lg px-1 py-2 text-xs font-medium whitespace-nowrap max-sm:flex-col max-sm:gap-1 ${tab === k ? "bg-ink-700 text-paper" : "text-mute hover:bg-ink-850 hover:text-paper"}`}><Icon className={`size-4 shrink-0 ${tab === k ? "text-brand-hi" : ""}`} />{name}</button>)}
          </div>
          {tab === "subs" ? <Subtitles segments={p.segments} cur={now} locked={locked} act={act} voiced={p.voice.on} plan={plan} /> : (
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
              {tab === "cover" && <CoverPanel p={p} time={time} locked={locked} sel={sel} onSel={setSel} seek={seek} change={change} />}
              {tab === "style" && <StylePanel p={p} locked={locked} change={change} onDefault={() => saveDefault("style", "Video mới sẽ dùng kiểu chữ này")} />}
              {tab === "canvas" && <CanvasPanel p={p} url={url} locked={locked} ready={ready} openSettings={openSettings} change={change} flush={flush} onDefault={() => saveDefault("canvas", "Video mới sẽ được đặt vào khung này, AI viết tiêu đề", { ...p.canvas, text: "", cut_top: 0, cut_bottom: 0 })} />}
              {tab === "voice" && <VoicePanel p={p} voices={settings?.voices || []} eleven={settings?.eleven || {}} openSettings={openSettings} onSettings={onSettings} plan={plan} video={video} locked={locked} change={change} job={job} onFix={(s) => { seek(s.start + 0.01); setTab("subs"); }} onDefault={() => saveDefault("voice", "Video mới sẽ được đọc bằng giọng này")} />}
              {tab === "music" && <MusicPanel p={p} tunes={settings?.tunes || []} onSettings={onSettings} video={video} locked={locked} change={change} flush={flush} onDefault={() => saveDefault("music", "Video mới sẽ dùng nhạc nền này")} />}
              {tab === "cut" && <CutPanel p={p} time={time} locked={locked} mark={mark} setMark={setMark} seek={seek} change={change} />}
              {tab === "ctx" && <ContextPanel p={p} locked={locked} change={change} translate={translate} job={job} onSrt={onSrt} />}
            </div>)}
        </aside>
      </div>

      {frame && <Modal wide title={`Khung hình lúc ${clock(time, true)}`} onClose={() => { if (frame !== "wait") URL.revokeObjectURL(frame); setFrame(null); }}>{frame === "wait" ? <div className="grid h-60 place-items-center"><Spin className="size-6" /></div> : <img src={frame} alt="Khung hình đúng như khi xuất" className="mx-auto max-h-[70dvh] rounded-lg" />}</Modal>}
      {result && <Modal wide title="Video đã xuất" onClose={() => setResult(false)}><video controls src={`${url}/output?v=${p.output_at}`} className="mx-auto max-h-[65dvh] max-w-full rounded-lg bg-black" /><div className="mt-4 flex justify-end gap-2"><a className="btn btn-soft" href={`${url}/srt?lang=vi`} download>Tải phụ đề .srt</a><a className="btn btn-main" href={`${url}/output?download=1`}><Download className="size-4" /> Tải video</a></div></Modal>}
    </div>
  );
}
