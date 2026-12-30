import { useEffect, useState } from "react";
import { Cookie, ExternalLink, KeyRound, RefreshCw, Trash2 } from "lucide-react";
import { api } from "./api";
import { Field, Modal, Spin, useToast } from "./ui";

const Code = ({ children }) => <code className="rounded bg-ink-800 px-1.5 py-0.5 text-paper">{children}</code>;
/** Dùng gói có sẵn của người dùng qua lệnh chính thức của hãng, không cần API key. */
const PLANS = {
  claude_code: { brand: "Claude", tool: "Claude Code", need: "gói tháng", how: <>Mở terminal, chạy <Code>claude</Code>, gõ <Code>/login</Code> và chọn tài khoản có gói tháng.</> },
  chatgpt: { brand: "ChatGPT", tool: "Codex", need: "tài khoản ChatGPT", how: <>Codex là công cụ chính thức của OpenAI, gói Free và Go cũng dùng được. Mở terminal, chạy <Code>codex login</Code> rồi chọn đăng nhập bằng ChatGPT. Chưa cài thì chạy <Code>npm i -g @openai/codex</Code> trước.</> },
};
const MODEL_NOTES = { opus: "Opus: dịch hay nhất, tốn giới hạn nhất", sonnet: "Sonnet: cân bằng", haiku: "Haiku: nhẹ nhất, hợp video dài", auto: "Tự chọn theo gói của bạn (nên dùng)" };

export default function Settings({ settings, onChange, onClose }) {
  const toast = useToast();
  const [pid, setPid] = useState(settings.provider);
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [url, setUrl] = useState("");
  const [asr, setAsr] = useState(settings.asr_model);
  const [voiceKey, setVoiceKey] = useState("");
  const [models, setModels] = useState([]);
  const [busy, setBusy] = useState("");
  const [result, setResult] = useState(null);
  const prov = settings.providers.find((x) => x.id === pid);
  const custom = pid === "custom", plan = PLANS[prov.kind], cc = settings[prov.kind], lab = settings.eleven || {};

  useEffect(() => { setKey(""); setModels([]); setResult(null); setModel(prov.model); setUrl(prov.base_url); }, [pid]);

  const save = async () => {
    const s = await api.put("/api/settings", { provider: pid, model, asr_model: asr, ...(key ? { api_key: key } : {}), ...(custom ? { base_url: url } : {}) });
    onChange(s); setKey("");
    return s;
  };
  const run = (name, fn) => async () => {
    setBusy(name); setResult(null);
    try { await fn(); } catch (e) { setResult({ bad: true, text: e.message }); } finally { setBusy(""); }
  };
  const saveVoiceKey = async (key) => { const { note, ...s } = await api.put("/api/eleven", { key }); onChange(s); setVoiceKey(""); toast(note || "Đã xóa key ElevenLabs", "ok"); };
  const canAsk = plan ? cc.logged_in : prov.has_key || key || (custom && url);

  return (
    <Modal title="Cài đặt" onClose={onClose}>
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); run("save", async () => { await save(); if (voiceKey.trim()) await saveVoiceKey(voiceKey); else toast("Đã lưu cài đặt", "ok"); onClose(); })(); }}>
        <Field label="Nhà cung cấp">
          <select className="field h-10" value={pid} onChange={(e) => setPid(e.target.value)}>
            {settings.providers.map((x) => <option key={x.id} value={x.id}>{x.name}{x.has_key ? " (đã có key)" : ""}</option>)}
          </select>
        </Field>
        {custom && <Field label="Base URL" hint="Ví dụ Ollama trên máy: http://localhost:11434/v1. Đổi địa chỉ sẽ xóa key cũ."><input className="field" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://.../v1" /></Field>}
        {plan && (
          <div className={`rounded-xl p-4 text-sm ${cc.logged_in ? "bg-ok/10" : "bg-logo/10"}`}>
            <div className="flex items-center gap-3">
              <span className={`size-2.5 shrink-0 rounded-full ${cc.logged_in ? "bg-ok" : "bg-logo"}`} />
              <b className="flex-1 font-semibold">{cc.logged_in ? `Đã đăng nhập gói ${plan.brand} ${cc.plan}` : cc.installed ? `${plan.tool} chưa đăng nhập ${plan.need}` : `Máy chưa cài ${plan.tool}`}</b>
              <button type="button" className="btn btn-soft h-8 px-3" disabled={!!busy} onClick={run("login", async () => onChange(await api.get("/api/settings?refresh=true")))}>{busy === "login" ? <Spin /> : <RefreshCw className="size-3.5" />} Kiểm tra lại</button>
            </div>
            {cc.logged_in && cc.used != null && <div className="mt-3">
              <div className="h-1.5 overflow-hidden rounded-full bg-ink-700"><div className={`h-full rounded-full ${cc.used >= 80 ? "bg-logo" : "bg-ok"}`} style={{ width: `${Math.min(100, cc.used)}%` }} /></div>
              <p className="mt-1.5">Đã dùng {cc.used}% hạn mức{cc.resets && `, làm mới ngày ${new Date(cc.resets * 1000).toLocaleDateString("vi")}`}</p></div>}
            <p className="mt-2 text-mute">{cc.logged_in ? `App gọi ${plan.tool} có sẵn trên máy này. Lượt dịch tính chung vào giới hạn sử dụng của gói.` : plan.how}</p>
          </div>
        )}
        {plan && <Field label="Model dịch"><select className="field h-10" value={model} onChange={(e) => setModel(e.target.value)}>
          {!cc.models.some((m) => m.id === model) && <option value={model}>{model} (gói này không còn)</option>}
          {cc.models.map((m) => <option key={m.id} value={m.id}>{MODEL_NOTES[m.id] || m.name || m.id}</option>)}</select></Field>}
        {!plan && <div>
          <Field label={custom ? "API key (nếu máy chủ yêu cầu)" : "API key"} hint="Key chỉ lưu trong file cài đặt trên máy này và chỉ gửi tới nhà cung cấp bạn chọn.">
            <input className="field font-mono" type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)}
              placeholder={prov.has_key ? `Đã lưu ${prov.key_hint}, để trống nếu không đổi` : "Dán API key vào đây"} />
          </Field>
          <div className="mt-2 flex gap-4 text-xs">
            {prov.key_url && <a className="inline-flex items-center gap-1 text-brand-hi hover:underline" href={prov.key_url} target="_blank" rel="noreferrer">Lấy API key <ExternalLink className="size-3" /></a>}
            {prov.has_key && <button type="button" className="inline-flex items-center gap-1 text-mute hover:text-paper" onClick={run("clear", async () => { onChange(await api.put("/api/settings", { provider: pid, clear_key: true })); })}><Trash2 className="size-3" /> Xóa key đã lưu</button>}
          </div>
        </div>}
        {!plan && <Field label="Model dịch" hint="Bấm “Lấy danh sách” để chọn trong các model mà key của bạn dùng được.">
          <div className="flex gap-2">
            <input className="field" list="models" value={model} onChange={(e) => setModel(e.target.value)} placeholder="Tên model" spellCheck={false} />
            <datalist id="models">{models.map((m) => <option key={m} value={m} />)}</datalist>
            <button type="button" className="btn btn-soft" disabled={!canAsk || !!busy} onClick={run("models", async () => {
              await save();
              const r = await api.post("/api/settings/models");
              setModels(r.models); setResult({ text: `Có ${r.models.length} model. Chọn một model bên dưới.` });
            })}>{busy === "models" ? <Spin /> : <RefreshCw className="size-4" />} Lấy danh sách</button>
          </div>
        </Field>}
        {models.length > 0 && (
          <div className="max-h-40 overflow-y-auto rounded-lg border border-ink-700 p-1">
            {models.filter((m) => !model || models.includes(model) || m.toLowerCase().includes(model.toLowerCase())).map((m) => (
              <button type="button" key={m} onClick={() => setModel(m)} className={`block w-full truncate rounded-md px-3 py-1.5 text-left font-mono text-xs ${m === model ? "bg-brand text-ink-950" : "hover:bg-ink-800"}`}>{m}</button>
            ))}
          </div>
        )}
        <Field label="Model nhận giọng nói" hint={settings.gpu ? "Chạy trên máy bạn bằng GPU. Bản lớn chính xác hơn; tải về một lần ở lần dùng đầu." : "Chạy trên máy bạn. Chưa dùng được GPU nên bản nhỏ sẽ nhanh hơn."}>
          <select className="field h-10" value={asr} onChange={(e) => setAsr(e.target.value)}>
            {settings.asr_models.map((m) => <option key={m} value={m}>Whisper {m}{m === "large-v3-turbo" ? " (nên dùng)" : ""}</option>)}
          </select>
        </Field>
        <details className="rounded-xl border border-ink-700 p-4 text-sm" open={lab.has_key}>
          <summary className="font-medium">Giọng đọc của ElevenLabs <span className="font-normal text-mute">({lab.has_key ? "đã có key" : "không bắt buộc"})</span></summary>
          <p className="mt-3 text-mute">App có sẵn bốn giọng đọc miễn phí ngay trên máy. Nhập API key thì thẻ Thuyết minh có thêm mọi giọng trong tài khoản ElevenLabs của bạn: lời thuyết minh sẽ được gửi tới ElevenLabs và tính vào gói của bạn. Key cần quyền Text to Speech và Voices (Read). Gói miễn phí của họ không cho dùng để kinh doanh.</p>
          <input className="field mt-3 font-mono" type="password" aria-label="API key ElevenLabs" autoComplete="off" spellCheck={false} value={voiceKey} onChange={(e) => setVoiceKey(e.target.value)}
            placeholder={lab.has_key ? `Đã lưu ${lab.key_hint}, để trống nếu không đổi` : "Dán API key vào đây rồi bấm Lưu"} />
          <div className="mt-2 flex gap-4 text-xs">
            <a className="inline-flex items-center gap-1 text-brand-hi hover:underline" href="https://elevenlabs.io/app/api/api-keys" target="_blank" rel="noreferrer">Lấy API key <ExternalLink className="size-3" /></a>
            {lab.has_key && <button type="button" className="inline-flex items-center gap-1 text-mute hover:text-paper" onClick={run("eleven", () => saveVoiceKey(""))}><Trash2 className="size-3" /> Xóa key đã lưu</button>}
          </div>
        </details>
        <details className="rounded-xl border border-ink-700 p-4 text-sm" open={settings.cookie_sites.length > 0}>
          <summary className="font-medium">Cookie để tải từ link <span className="font-normal text-mute">({settings.cookie_sites.length ? `có ${settings.cookie_sites.length} trang` : "chỉ cần cho Douyin và trang bắt đăng nhập"})</span></summary>
          <p className="mt-3 text-mute">Mở trang đó trong trình duyệt, dùng tiện ích xuất cookie dạng <b className="font-medium text-paper">cookies.txt</b> cho riêng trang đang mở, rồi nạp file vào đây. File cookie có thể dùng để vào tài khoản của bạn, nên đừng gửi cho ai.</p>
          {settings.cookie_sites.length > 0 && <p className="mt-2 max-h-20 overflow-y-auto break-words">Đã có: {settings.cookie_sites.join(", ")}</p>}
          <div className="mt-3 flex gap-2">
            <label className="btn btn-soft cursor-pointer focus-within:outline-2"><Cookie className="size-4" /> Nạp file cookies.txt
              <input type="file" accept=".txt,text/plain" className="sr-only" onChange={(e) => { const f = e.target.files[0]; e.target.value = ""; if (f) run("cookie", async () => { const r = await fetch("/api/cookies", { method: "PUT", body: f }); const d = await r.json(); if (!r.ok) throw new Error(d.detail); onChange({ ...settings, ...d }); setResult({ text: "Đã nạp cookie." }); })(); }} /></label>
            {settings.cookie_sites.length > 0 && <button type="button" className="btn btn-ghost" onClick={run("cookie", async () => onChange({ ...settings, ...(await api.del("/api/cookies")) }))}><Trash2 className="size-4" /> Xóa hết</button>}
          </div>
        </details>
        {result && <p role="alert" className={`rounded-lg px-3 py-2 text-sm break-words ${result.bad ? "bg-brand/15 text-brand-hi" : "bg-ok/10 text-ok"}`}>{result.text}</p>}
        <div className="flex flex-wrap justify-end gap-2 border-t border-ink-800 pt-4">
          <button type="button" className="btn btn-soft" disabled={!canAsk || !model || !!busy} onClick={run("test", async () => {
            await save();
            const r = await api.post("/api/settings/test");
            setResult({ text: `Kết nối tốt: “${r.zh}” → “${r.vi}”` });
          })}>{busy === "test" ? <Spin /> : <KeyRound className="size-4" />} Lưu và dịch thử</button>
          <button className="btn btn-main" disabled={!!busy}>{busy === "save" && <Spin />} Lưu</button>
        </div>
      </form>
    </Modal>
  );
}
