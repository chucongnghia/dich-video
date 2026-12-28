import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Check, Loader2, Pause, Play, Square, Trash2, TriangleAlert, X } from "lucide-react";
import { clock, remain, unclock } from "./api";

const Toast = createContext(() => {});
export const useToast = () => useContext(Toast);

export function ToastHost({ children }) {
  const [items, set] = useState([]);
  const push = useCallback((text, kind = "error") => {
    const id = Math.random();
    set((l) => [...l.slice(-2), { id, text, kind }]);
    setTimeout(() => set((l) => l.filter((x) => x.id !== id)), kind === "error" ? 8000 : 3000);
  }, []);
  return (
    <Toast.Provider value={push}>
      {children}
      <div role="status" className="fixed right-4 bottom-4 z-50 flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2">
        {items.map((t) => (
          <div key={t.id} className="flex items-start gap-3 rounded-xl border border-ink-700 bg-ink-850 p-3 text-sm shadow-2xl">
            {t.kind === "error" ? <TriangleAlert className="mt-0.5 size-4 shrink-0 text-brand-hi" /> : <Check className="mt-0.5 size-4 shrink-0 text-ok" />}
            <p className="min-w-0 flex-1 break-words">{t.text}</p>
            <button className="text-mute hover:text-paper" aria-label="Đóng thông báo" onClick={() => set((l) => l.filter((x) => x.id !== t.id))}><X className="size-4" /></button>
          </div>
        ))}
      </div>
    </Toast.Provider>
  );
}

export function Modal({ title, onClose, children, wide }) {
  const ref = useRef(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} onClick={(e) => e.target === ref.current && ref.current.close()} aria-label={title}
      className={`m-auto w-[calc(100vw-2rem)] ${wide ? "max-w-5xl" : "max-w-xl"} rounded-2xl border border-ink-700 bg-ink-900 p-0 text-paper shadow-2xl backdrop:bg-black/70`}>
      <div className="flex items-center justify-between border-b border-ink-800 px-5 py-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button className="icon-btn" aria-label="Đóng" onClick={() => ref.current.close()}><X className="size-5" /></button>
      </div>
      <div className="p-5">{children}</div>
    </dialog>
  );
}

export const Spin = ({ className = "size-4" }) => <Loader2 className={`${className} animate-spin`} />;

export const Bar = ({ value }) => (
  <div className="h-1.5 overflow-hidden rounded-full bg-ink-700" role="progressbar" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
    <div className="h-full rounded-full bg-brand transition-[width] duration-300" style={{ width: `${value * 100}%` }} />
  </div>
);

export const Field = ({ label, hint, children }) => (
  <label className="block">
    <span className="mb-1.5 block text-sm font-medium">{label}</span>
    {children}
    {hint && <span className="mt-1.5 block text-xs text-mute">{hint}</span>}
  </label>
);

export function Switch({ checked, onChange, label, disabled }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className={`relative h-5 w-9 shrink-0 rounded-full transition disabled:opacity-40 ${checked ? "bg-brand" : "bg-ink-600"}`}>
      <span className={`absolute top-0.5 left-0.5 size-4 rounded-full bg-white transition ${checked ? "translate-x-4" : ""}`} />
    </button>
  );
}

export const Slider = ({ label, show, hint, onChange, ...range }) => (
  <label className="block text-sm"><span className="mb-1.5 flex justify-between font-medium">{label}<span className="text-mute tabular-nums">{show}</span></span>
    <input type="range" className="w-full accent-brand" {...range} onChange={(e) => onChange(+e.target.value)} />{hint && <span className="mt-1 block text-xs text-mute">{hint}</span>}</label>
);

/** Một ô chọn có nút nghe thử: giọng đọc hoặc bản nhạc. what: đọc lên cho người dùng trình đọc màn hình. */
export const Choice = ({ on, name, note, what, heard, onListen, onPick, onRemove }) => (
  <div className={`flex min-w-0 items-center gap-1 rounded-xl p-1.5 ring-1 transition ${on ? "bg-ink-800 ring-brand" : "bg-ink-850 ring-ink-800 hover:ring-ink-600"}`}>
    {onListen && <button className="icon-btn shrink-0" aria-label={heard ? "Dừng nghe thử" : `Nghe thử ${what}`} title="Nghe thử" onClick={onListen}>{heard ? <Pause className="size-4 fill-current" /> : <Play className="size-4 fill-current" />}</button>}
    <button role="radio" aria-checked={on} title={name} className="min-w-0 flex-1 rounded-md px-1 py-1 text-left" onClick={onPick}><span className="block truncate text-sm font-medium">{name}</span><span className="block truncate text-xs text-mute first-letter:uppercase">{note}</span></button>
    {onRemove && <button className="icon-btn size-7 shrink-0" aria-label={`Xóa ${what}`} title="Xóa" onClick={onRemove}><Trash2 className="size-3.5" /></button>}
  </div>
);

/** Ô nhập mốc thời gian: chỉ áp dụng khi rời ô hoặc nhấn Enter. */
export function TimeInput({ value, onCommit, label, disabled }) {
  const [text, setText] = useState(null);
  const commit = () => { const v = text === null ? null : unclock(text); if (v !== null) onCommit(v); setText(null); };
  return (
    <input data-own-undo aria-label={label} disabled={disabled} value={text ?? clock(value, true)} onChange={(e) => setText(e.target.value)} onBlur={commit}
      onKeyDown={(e) => { if (e.key === "Enter") e.target.blur(); if (e.key === "Escape") setText(null); }}
      className="w-[5.6rem] rounded border border-transparent bg-transparent px-1 py-0.5 text-xs text-mute tabular-nums hover:border-ink-600 focus:border-brand focus:text-paper focus:outline-none" />
  );
}

const STAGES = { download: "Tải video", detect: "Nhận diện", translate: "Dịch", voice: "Thuyết minh", render: "Xuất video" };
export function JobBar({ p, onCancel }) {
  const left = remain(p);
  return (
    <div className="rounded-xl border border-ink-700 bg-ink-850 p-4">
      <div className="mb-3 flex items-center gap-3">
        <Spin className="size-4 shrink-0 text-brand-hi" />
        <p className="min-w-0 flex-1 text-sm">
          <b className="font-semibold">{STAGES[p.stage] || "Đang chờ"}</b>
          <span className="text-mute">: {p.message}</span>
        </p>
        <span className="shrink-0 text-right text-sm text-mute tabular-nums">{Math.round(p.progress * 100)}%{left && <span className="max-sm:hidden">, {left}</span>}</span>
        <button className="btn btn-soft h-8 px-3" onClick={onCancel}><Square className="size-3 fill-current" /> Dừng</button>
      </div>
      <Bar value={p.progress} />
    </div>
  );
}
