import { memo, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Combine, Languages, LocateFixed, Mic, MicOff, Play, Plus, Replace, Scissors, Trash2 } from "lucide-react";
import { clock } from "./api";
import { spoken } from "./lettering";
import { TimeInput } from "./ui";
import { Pace } from "./Voice";

/** Cuộn danh sách tới dòng này. Màn hình hẹp thì danh sách không cuộn riêng nên để yên, khỏi kéo cả trang đi mất khỏi video. */
function reveal(el, tries = 6) {
  const a = el.getBoundingClientRect(), b = el.parentElement.getBoundingClientRect(), by = Math.min(0, a.top - b.top) + Math.max(0, a.bottom - b.bottom);
  if (Math.abs(by) < 1) return;
  if (Math.abs(by) < b.height && tries === 6) return el.parentElement.scrollBy({ top: by, behavior: "smooth" });
  el.parentElement.scrollBy({ top: a.top - b.top - b.height / 3, behavior: "instant" }); // xa thì nhảy thẳng tới
  if (tries) requestAnimationFrame(() => reveal(el, tries - 1)); // các dòng vừa hiện ra mới biết cao bao nhiêu, nên phải ngắm lại
}

/** voiced: video có thuyết minh; speed: tốc độ đọc câu này, 0 là không kịp đọc; who: người đang nói, với video có chữ rải khắp hình. */
const Row = memo(function Row({ s, on, locked, act, last, voiced, speed, who }) {
  const ref = useRef(null);
  useEffect(() => { if (on && !ref.current.contains(document.activeElement)) reveal(ref.current); }, [on]);
  const cps = Math.round(s.vi.length / Math.max(0.1, s.end - s.start));
  const keys = (e) => { // Enter sang câu kế, Shift+Enter xuống dòng
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    ref.current.nextElementSibling?.querySelector("textarea")?.focus();
  };
  return (
    <li ref={ref} className={`group rounded-lg p-3 [contain-intrinsic-size:auto_110px] [content-visibility:auto] ${on ? "bg-ink-800 ring-1 ring-brand/60" : "hover:bg-ink-850"}`}>
      <div className="flex flex-wrap items-center gap-1">
        <button className="icon-btn size-7" aria-label="Phát từ câu này" onClick={() => act.play(s)}><Play className="size-3.5 fill-current" /></button>
        <TimeInput label="Bắt đầu" disabled={locked} value={s.start} onCommit={(v) => act.time(s, v, s.end)} />
        <TimeInput label="Kết thúc" disabled={locked} value={s.end} onCommit={(v) => act.time(s, s.start, v)} />
        <span className="ml-auto flex opacity-60 transition group-hover:opacity-100 group-focus-within:opacity-100">
          <button className="icon-btn size-7" title="Dịch lại câu này" aria-label="Dịch lại câu này" disabled={locked || !s.zh} onClick={() => act.translate(s)}><Languages className="size-3.5" /></button>
          <button className="icon-btn size-7" title="Tách làm hai câu" aria-label="Tách làm hai câu" disabled={locked} onClick={() => act.split(s)}><Scissors className="size-3.5" /></button>
          <button className="icon-btn size-7" title="Gộp với câu sau" aria-label="Gộp với câu sau" disabled={locked || last} onClick={() => act.merge(s)}><Combine className="size-3.5" /></button>
          <button className="icon-btn size-7" title="Xóa câu" aria-label="Xóa câu" disabled={locked} onClick={() => act.remove(s)}><Trash2 className="size-3.5" /></button>
        </span>
      </div>
      <div className="mt-1 flex items-center gap-1">
        <input lang="zh" aria-label="Câu gốc" value={s.zh} disabled={locked} onChange={(e) => act.text(s, "zh", e.target.value)} placeholder="Câu gốc"
          className="min-w-0 flex-1 bg-transparent px-1 text-sm text-mute placeholder:text-ink-600 focus:text-paper focus:outline-none" />
        {s.spot && <span className="max-w-32 shrink-0 truncate rounded bg-ink-700 px-1.5 py-0.5 text-xs text-mute" title={who ? `Lời thoại, người đứng gần nhất là ${who}` : undefined}>{s.spot.role === "tale" ? "Lời kể" : who || "Lời thoại"}</span>}
        {(s.spot?.at || s.spot?.size) && <button className="icon-btn size-7" title="Đưa chữ về chỗ của chữ gốc" aria-label="Đưa chữ về chỗ của chữ gốc" disabled={locked} onClick={() => act.spot(s.id, { at: null, size: null })}><LocateFixed className="size-3.5" /></button>}
        {cps > 17 && s.vi && <span className="shrink-0 rounded bg-logo/15 px-1.5 py-0.5 text-xs text-logo" title="Nhiều chữ so với thời gian hiện, người xem khó đọc kịp">{cps} ký tự/giây</span>}
        {voiced && (s.mute ? <span className="shrink-0 rounded bg-ink-700 px-1.5 py-0.5 text-xs text-mute">không đọc</span> : <Pace speed={speed} />)}
        {voiced && <button className="icon-btn size-7" aria-pressed={!!s.mute} title={s.mute ? "Thuyết minh đọc lại câu này" : "Thuyết minh bỏ qua câu này"} aria-label="Thuyết minh bỏ qua câu này" disabled={locked || !s.vi.trim()} onClick={() => act.mute(s)}>{s.mute ? <MicOff className="size-3.5" /> : <Mic className="size-3.5" />}</button>}
      </div>
      <textarea lang="vi" spellCheck={false} aria-label="Câu dịch tiếng Việt" rows={1} value={s.vi} disabled={locked} onChange={(e) => act.text(s, "vi", e.target.value)} onKeyDown={keys} onFocus={() => act.focus(s)} placeholder="Chưa dịch"
        className="mt-1 field-sizing-content w-full resize-none rounded-md border border-ink-700 bg-ink-950 px-2.5 py-1.5 text-[0.95rem] leading-snug placeholder:text-ink-600 focus:border-brand focus:outline-none" />
    </li>
  );
});

/** Bảng tên, tiêu đề trên hình. Một tên treo ở nhiều cảnh thì sửa một lần là đổi hết. */
function Tag({ tag, on, locked, act }) {
  const ref = useRef(null);
  useEffect(() => { if (on) reveal(ref.current); }, [on]);
  return (
    <li ref={ref} className={`flex items-center gap-1.5 rounded-lg p-1 ${on ? "bg-ink-800 ring-1 ring-brand/60" : ""}`}>
      <button className="icon-btn size-7 shrink-0" title={`Xem ở ${clock(tag.start)}`} aria-label={`Xem ${tag.zh}`} onClick={() => act.show(tag)}><Play className="size-3.5 fill-current" /></button>
      <span lang="zh" className="w-24 shrink-0 truncate text-sm text-mute" title={tag.zh}>{tag.zh}</span>
      <input lang="vi" spellCheck={false} className="field min-w-0 flex-1 py-1" aria-label={`Tên tiếng Việt của ${tag.zh}`} placeholder="Chưa dịch" value={tag.vi} disabled={locked} onChange={(e) => act.tag(tag, e.target.value)} />
      <span className="w-14 shrink-0 text-right text-xs text-mute tabular-nums">{tag.title ? "tiêu đề" : `${tag.ids.length} cảnh`}</span>
      <button className="icon-btn size-7 shrink-0" title="Bỏ chữ này, để hình như gốc" aria-label={`Bỏ ${tag.zh}`} disabled={locked} onClick={() => act.untag(tag)}><Trash2 className="size-3.5" /></button>
    </li>
  );
}

/** Tìm nguyên từ: thay “anh” thì không đụng tới “nhanh”. Đầu câu viết hoa thì chữ thay vào cũng viết hoa. */
function replacer(find, to) {
  const re = new RegExp(`(?<![\\p{L}\\p{N}])${find.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\p{L}\\p{N}])`, "giu");
  const up = (c) => c !== c.toLowerCase();
  return {
    count: (t) => t.match(re)?.length || 0,
    apply: (t) => t.replace(re, (m) => (up(m[0]) && to && !up(to[0]) ? to[0].toUpperCase() + to.slice(1) : to)),
  };
}

export default memo(function Subtitles({ segments, cur, locked, act, voiced, plan }) {
  const speeds = useMemo(() => new Map(plan ? [...plan.lines.map((l) => [l.id, l.speed]), ...plan.lost.map((id) => [id, 0])] : []), [plan]);
  const [q, setQ] = useState("");
  const [swap, setSwap] = useState(null); // null: đang ẩn ô thay thế
  const [open, setOpen] = useState(false); // đang mở phần bảng tên
  const [said, tags, names] = useMemo(() => {
    const by = new Map();
    for (const s of segments) if (!spoken(s)) {
      const k = s.spot.role + s.zh, tag = by.get(k) || { zh: s.zh, vi: "", title: s.spot.role === "title", start: s.start, end: s.end, ids: [] };
      tag.ids.push(s.id); tag.vi ||= s.vi; by.set(k, tag);
    }
    return [segments.filter(spoken), [...by.values()], new Map([...by.values()].filter((t) => !t.title).map((t) => [t.zh, t.vi || t.zh]))];
  }, [segments]);
  const key = q.trim().toLowerCase(), match = (s) => !key || s.zh.includes(q.trim()) || s.vi.toLowerCase().includes(key);
  const list = said.filter(match), shown = tags.filter(match), lastId = said.at(-1)?.id, onTag = tags.find((t) => t.ids.includes(cur));
  useEffect(() => { if (onTag) setOpen(true); }, [onTag?.zh]);
  const re = swap !== null && key ? replacer(q, swap.trim()) : null;
  const hits = re ? segments.reduce((n, s) => n + re.count(s.vi), 0) : 0;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-2 p-3" data-own-undo>
        <div className="flex gap-2">
          <input className="field" type="search" placeholder={`Tìm trong ${said.length} câu`} aria-label="Tìm phụ đề" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className={`btn btn-soft px-3 ${swap !== null ? "text-brand-hi" : ""}`} aria-expanded={swap !== null} aria-label="Tìm và thay thế" title="Tìm và thay thế" onClick={() => setSwap(swap === null ? "" : null)}><Replace className="size-4" /></button>
          <button className="btn btn-soft" disabled={locked} onClick={act.add}><Plus className="size-4" /> Thêm câu</button>
        </div>
        {swap !== null && (
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (hits && !locked) act.replace(re.apply, hits); }}>
            <input className="field" autoFocus placeholder="Thay bằng" aria-label="Thay bằng" value={swap} onChange={(e) => setSwap(e.target.value)} />
            <button className="btn btn-soft" disabled={locked || !hits}>{key ? `Thay ${hits} chỗ` : "Gõ từ cần tìm"}</button>
          </form>
        )}
      </div>
      {shown.length > 0 && (
        <details className="group/tags mx-3 mb-2 shrink-0 rounded-lg bg-ink-850" open={open || !!key} onToggle={(e) => !key && setOpen(e.currentTarget.open)}>
          <summary className="flex list-none items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium">Tiêu đề, bảng tên trên hình <span className="text-mute">{shown.length}</span><ChevronDown className="ml-auto size-4 text-mute transition group-open/tags:rotate-180" /></summary>
          <ul className="max-h-[38dvh] space-y-0.5 overflow-y-auto px-2 pb-2">{shown.map((t) => <Tag key={`${t.title}${t.zh}`} tag={t} on={t === onTag} locked={locked} act={act} />)}</ul>
        </details>)}
      {tags.length > 0 && !key && <p className="px-4 pb-2 text-xs text-mute">Mỗi câu nằm đúng chỗ chữ gốc. Bấm vào chữ trên hình rồi kéo để dời, kéo chấm tròn ở góc để to nhỏ.</p>}
      {list.length ? (
        <ol className="min-h-0 flex-1 space-y-1 overflow-y-auto px-3 pb-4">{list.map((s) => <Row key={s.id} s={s} on={s.id === cur} locked={locked} act={act} last={s.id === lastId} voiced={voiced} speed={speeds.get(s.id)} who={s.spot?.who && (names.get(s.spot.who) ?? s.spot.who)} />)}</ol>
      ) : <p className="p-8 text-center text-sm text-mute">{key ? "Không có câu nào khớp." : locked ? "App đang nhận diện, phụ đề sẽ hiện ở đây." : "Chưa có phụ đề. Bạn có thể thêm câu bằng tay, hoặc nạp file .srt trong thẻ Bối cảnh."}</p>}
    </div>
  );
});
