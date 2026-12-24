import { useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { KeyRound } from "lucide-react";
import "./index.css";
import { api } from "./api";
import { Spin, ToastHost, useToast } from "./ui";
import Home from "./Home";
import Editor from "./Editor";
import Settings from "./Settings";

const route = () => location.hash.match(/^#\/p\/([0-9a-f]{12})$/)?.[1] || null;

function App() {
  const toast = useToast();
  const [pid, setPid] = useState(route);
  const [settings, setSettings] = useState(null);
  const [open, setOpen] = useState(false);
  useEffect(() => { const f = () => setPid(route()); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  useEffect(() => { api.get("/api/settings").then(setSettings, (e) => toast(e.message)); }, []);
  const openSettings = useCallback(() => { setOpen(true); if (!settings) api.get("/api/settings").then(setSettings, (e) => { setOpen(false); toast(e.message); }); }, [settings, toast]);
  return (
    <>
      {pid ? <Editor key={pid} pid={pid} settings={settings} onSettings={setSettings} openSettings={openSettings} /> : (
        <>
          <header className="border-b border-ink-800">
            <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
              <a href="#/" className="flex items-center gap-2.5 text-lg font-bold"><span className="grid h-7 w-9 place-items-center rounded-md bg-brand text-sm text-ink-950">译</span> Dịch Video</a>
              <button className="btn btn-ghost" onClick={openSettings}><KeyRound className="size-4" /> <span className="max-sm:sr-only">Cài đặt</span><span className={`size-2 rounded-full ${settings?.ready ? "bg-ok" : "bg-logo"}`} title={settings?.ready ? "Đã sẵn sàng" : "Chưa cài đặt"} /></button>
            </div>
          </header>
          <Home settings={settings} onSettings={setSettings} openSettings={openSettings} />
        </>
      )}
      {open && !settings && <div className="fixed inset-0 z-40 grid place-items-center bg-black/70" role="status" aria-label="Đang tải cài đặt"><Spin className="size-7" /></div>}
      {open && settings && <Settings settings={settings} onChange={setSettings} onClose={() => setOpen(false)} />}
    </>
  );
}
createRoot(document.getElementById("root")).render(<ToastHost><App /></ToastHost>);
