import { useState } from "react";
import { AudioLines, Check, Gauge, RefreshCw } from "lucide-react";
import { api, clock, times } from "./api";
import { spoken } from "./lettering";
import { Choice, Slider, Spin, Switch, useToast } from "./ui";
import { useSample } from "./useSound";

export const FAST = 1.5; // từ tốc độ này trở lên thì báo cho người dùng biết là đọc vội

const SLIDERS = [["speed", "Tốc độ đọc", 0.8, 1.6, 0.05, times, "Chỗ nào nhiều chữ quá thì app tự đọc nhanh hơn mức này."],
  ["volume", "Độ to giọng đọc", 0.3, 2, 0.05, (v) => `${Math.round(v * 100)}%`],
  ["original", "Tiếng gốc trong lúc đọc", 0, 1, 0.05, (v) => (v ? `${Math.round(v * 100)}%` : "Tắt hẳn")]];

/** Giọng trong tài khoản ElevenLabs của người dùng: nghe thử, tìm và chọn. */
function LabVoices({ list, name, has, letters, heard, listen, pick, openSettings, onSettings }) {
  const [find, setFind] = useState(""), [busy, setBusy] = useState(""), toast = useToast();
  const chosen = name.startsWith("el_"), gone = chosen && !list.some((x) => x.id === name);
  const words = find.trim().toLowerCase(), shown = list.filter((x) => `${x.name} ${x.sex}`.toLowerCase().includes(words));
  const wait = async (what, fn) => { setBusy(what); try { await fn(); } catch (e) { toast(e.message); } finally { setBusy(""); } };
  const hear = (id) => (heard === id ? listen(id) : wait(id, async () => listen(id, (await api.post(`/api/eleven/sample/${id}`)).url)));
  if (!has) return <p className="text-xs text-mute">{chosen ? "Giọng đang chọn cần API key của ElevenLabs. " : "Có tài khoản ElevenLabs thì dùng được cả giọng của bạn ở đó. "}<button type="button" className="text-brand-hi hover:underline" onClick={openSettings}>Nhập API key</button></p>;
  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-2"><p className="text-xs text-mute">Giọng ElevenLabs của bạn ({list.length})</p>
        <button type="button" className="inline-flex items-center gap-1 text-xs text-mute hover:text-paper" disabled={!!busy} onClick={() => wait("list", async () => onSettings(await api.post("/api/eleven/voices")))}>{busy === "list" ? <Spin className="size-3" /> : <RefreshCw className="size-3" />} Tải lại danh sách</button></div>
      {list.length > 8 && <input className="field mb-2 h-9" type="search" aria-label="Tìm giọng ElevenLabs" placeholder="Tìm theo tên, nam, nữ, tiếng Việt..." value={find} onChange={(e) => setFind(e.target.value)} />}
      {gone && <p className="mb-2 text-xs text-logo">Giọng đang chọn không có trong danh sách này nữa. Hãy chọn giọng khác, hoặc tải lại danh sách.</p>}
      {!list.length && <p className="text-xs text-mute">Chưa có giọng nào. Thêm giọng vào My Voices ở ElevenLabs rồi tải lại danh sách; key cũng cần quyền Voices (Read).</p>}
      {list.length > 0 && !shown.length && <p className="text-xs text-mute">Không có giọng nào khớp.</p>}
      <div role="radiogroup" aria-label="Giọng ElevenLabs" className="grid max-h-64 grid-cols-2 gap-2 overflow-y-auto p-px">{shown.map((x) => (
        <Choice key={x.id} on={name === x.id} name={x.name} note={busy === x.id ? "Đang đọc thử..." : x.sex} what={`giọng ${x.name}`} heard={heard === x.id} onPick={() => pick(x.id)} onListen={() => !busy && hear(x.id)} />))}
      </div>
      <p className="mt-2 text-xs text-mute">ElevenLabs tính theo số ký tự: nghe thử tốn khoảng 75 ký tự ở lần đầu của mỗi giọng{letters > 0 && `, đọc cả video này khoảng ${letters.toLocaleString("vi")} ký tự`}. Câu nào đọc rồi thì đổi tốc độ hay tạo lại không tốn thêm.</p>
    </div>
  );
}

export function VoicePanel({ p, voices, eleven, plan, video, locked, change, job, onFix, onDefault, openSettings, onSettings }) {
  const v = p.voice, set = (o, tag) => change("voice", (x) => ({ ...x, ...o }), tag);
  const [heard, listen, stop] = useSample(video);
  const lines = p.segments.filter((s) => s.vi.trim() && !s.mute && spoken(s)), say = lines.length, letters = lines.reduce((n, s) => n + s.vi.length, 0);
  const ok = p.voice_ready && !locked;
  const by = new Map(p.segments.map((s) => [s.id, s]));
  const hard = plan ? [...plan.lost.map((id) => [by.get(id), 0]), ...plan.lines.filter((l) => l.speed >= FAST).map((l) => [by.get(l.id), l.speed])]
    .filter(([s]) => s).sort((a, b) => a[0].start - b[0].start) : [];
  const calm = ok && plan?.calm < plan?.rate ? plan.calm : 0; // cho video chạy chậm lại từng này thì khỏi phải đọc vội
  return <>
    <div className="flex items-start justify-between gap-4">
      <div><p className="text-sm font-medium">Đọc thuyết minh tiếng Việt</p><p className="mt-1 text-xs text-mute">Một giọng Việt đọc phụ đề đã dịch, tiếng gốc tự nhỏ lại trong lúc đọc.</p></div>
      <Switch label="Đọc thuyết minh tiếng Việt" checked={v.on} disabled={locked} onChange={(on) => set({ on })} />
    </div>
    {v.on && <>
      <div className={`rounded-xl p-3 text-sm ${ok ? "bg-ok/10" : "bg-ink-850"}`}>
        <p className={`flex gap-2 ${ok ? "text-ok" : ""}`}>{ok && <Check className="mt-0.5 size-4 shrink-0" />}{
          locked ? "Đang xử lý, đợi xong rồi chỉnh tiếp." : !say ? "Chưa có câu nào được dịch để đọc."
            : ok ? "Giọng đọc đã khớp với phụ đề. Bấm phát video để nghe." : p.voice_at ? "Phụ đề, giọng hoặc tốc độ đã đổi, giọng đọc chưa theo kịp." : "Chưa tạo giọng đọc. Tạo để nghe thử ở đây, hoặc cứ xuất video, app sẽ tự tạo."}</p>
        {!locked && !ok && say > 0 && <button className="btn btn-main mt-3 w-full" onClick={() => { stop(); job("voice"); }}><AudioLines className="size-4" /> {p.voice_at ? "Cập nhật giọng đọc" : `Tạo giọng đọc (${say} câu)`}</button>}
      </div>
      <fieldset disabled={locked} className="space-y-5">
        <div>
          <div role="radiogroup" aria-label="Giọng đọc" className="grid grid-cols-2 gap-2">{voices.filter((x) => !x.lab).map(({ id, name, sex }) => (
            <Choice key={id} on={v.name === id} name={name} note={sex} what={`giọng ${name}`} heard={heard === id} onPick={() => set({ name: id })}
              onListen={() => listen(id, `/giong/${id}.m4a?3`)} />))} {/* thay file mẫu thì tăng số, không thì trình duyệt vẫn phát bản cũ */}
          </div>
          {v.name === "adam" && <p className="mt-2 text-xs text-mute">AI đọc trước lời thuyết minh rồi chọn cho từng câu: kể thường, trầm buồn, căng thẳng hay hào hứng.</p>}
        </div>
        {voices.length > 0 && <LabVoices list={voices.filter((x) => x.lab)} name={v.name} has={eleven.has_key} letters={letters} heard={heard} listen={listen} pick={(id) => set({ name: id })} openSettings={openSettings} onSettings={onSettings} />}
        {SLIDERS.map(([k, n, a, b, s, show, hint]) => (
          <Slider key={k} label={n} show={show(v[k])} hint={hint} min={a} max={b} step={s} value={v[k]} onChange={(x) => set({ [k]: x }, `voice:${k}`)} />))}
        <div className="flex items-center justify-between gap-4 text-sm"><span>Vẫn hiện phụ đề Việt trên hình</span><Switch label="Vẫn hiện phụ đề Việt trên hình" checked={v.subs} disabled={locked} onChange={(subs) => set({ subs })} /></div>
        <button className="btn btn-soft w-full" onClick={onDefault}>Dùng giọng này cho video mới</button>
      </fieldset>
      {hard.length > 0 && (
        <div className="border-t border-ink-800 pt-4">
          <p className="mb-1 text-sm font-medium">{hard.length} câu bị đọc vội</p>
          <p className="mb-3 text-xs text-mute">Những chỗ này nhiều lời mà ít thời gian. Bấm vào câu để rút gọn, gộp với câu sau hoặc cho thuyết minh bỏ qua.{calm > 0 && " Nếu người kể gốc nói quá nhanh thì cho cả video chạy chậm lại."}</p>
          {calm > 0 && <button className="btn btn-soft mb-3 w-full" disabled={locked} onClick={() => { stop(); change("rate", calm); job("voice"); }}><Gauge className="size-4" /> Cho video chạy {times(calm)} rồi đọc lại</button>}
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
