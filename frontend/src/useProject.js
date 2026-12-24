import { useCallback, useEffect, useRef, useState } from "react";
import { api, isBusy } from "./api";

/** Dữ liệu của một video: tải về, theo dõi tiến độ, tự lưu, hoàn tác và làm lại. */
export function useProject(pid, toast, onDone) {
  const url = `/api/projects/${pid}`;
  const [p, setP] = useState(null);
  const [gone, setGone] = useState("");
  const [saved, setSaved] = useState("ok");
  const [can, setCan] = useState({ undo: false, redo: false });
  // cur luôn là bản mới nhất, kể cả khi React chưa kịp vẽ lại; mọi thay đổi đều đi qua write.
  const cur = useRef(null), dirty = useRef({}), timer = useRef(0), saving = useRef(Promise.resolve());
  const past = useRef([]), future = useRef([]), done = useRef(onDone);
  done.current = onDone;
  const locked = isBusy(p);

  const write = useCallback((f) => { cur.current = f(cur.current); setP(cur.current); }, []);
  const mark = useCallback(() => setCan({ undo: past.current.length > 0, redo: future.current.length > 0 }), []);
  const load = useCallback(async () => {
    try {
      const d = await api.get(url);
      past.current = []; future.current = []; mark();
      write(() => d);
    } catch (e) { setGone(e.message); }
  }, [url, write, mark]);
  useEffect(() => { load(); }, [load]);

  // Đang chạy: hỏi trạng thái nhẹ, chỉ tải lại toàn bộ khi có dữ liệu mới.
  useEffect(() => {
    if (!locked) return;
    let stop = false, t;
    const tick = async () => {
      try {
        const { name: _, ...s } = await api.get(`${url}/status`);
        if (stop) return;
        const o = cur.current;
        if (!isBusy(s) || s.done !== o.done || s.total !== o.total || s.has_proxy !== o.has_proxy || s.info.duration !== o.info.duration) await load();
        else write((x) => ({ ...x, ...s }));
        if (!isBusy(s)) done.current(s, s.output_at !== o.output_at);
      } catch { /* mất kết nối tạm thời: thử lại ở nhịp sau */ }
      if (!stop) t = setTimeout(tick, 900);
    };
    t = setTimeout(tick, 400);
    return () => { stop = true; clearTimeout(t); };
  }, [locked, url, load, write]);

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    saving.current = saving.current.catch(() => {}).then(async () => {
      const body = dirty.current;
      if (!Object.keys(body).length) return;
      dirty.current = {};
      setSaved("busy");
      const text = JSON.stringify(body);
      try {
        const now = await api.patch(url, body, { keepalive: text.length < 20000 }); // {stale, voice_ready}
        write((x) => ({ ...x, ...now }));
        setSaved(Object.keys(dirty.current).length ? "wait" : "ok");
      }
      catch (e) { dirty.current = { ...body, ...dirty.current }; setSaved("bad"); throw e; }
    });
    return saving.current;
  }, [url, write]);
  const put = useCallback((key, v) => {
    write((x) => ({ ...x, [key]: v }));
    dirty.current[key] = v;
    setSaved("wait"); mark();
    clearTimeout(timer.current);
    timer.current = setTimeout(() => flush().catch((e) => toast(`Chưa lưu được: ${e.message}`)), 700);
  }, [write, mark, flush, toast]);
  useEffect(() => {
    const f = (e) => { if (Object.keys(dirty.current).length) { flush().catch(() => {}); e.preventDefault(); } };
    addEventListener("beforeunload", f);
    return () => { removeEventListener("beforeunload", f); flush().catch(() => {}); };
  }, [flush]);

  /** tag: gõ liền một mạch hay kéo liền một mạch (cùng tag) thì hoàn tác một lần là hết. */
  const change = useCallback((key, val, tag = "") => {
    const old = cur.current[key], v = typeof val === "function" ? val(old) : val;
    if (v === old) return;
    const last = past.current.at(-1), now = Date.now();
    if (tag && last?.tag === tag && now - last.at < 1200) last.at = now;
    else past.current = [...past.current.slice(-99), { key, v: old, tag, at: now }];
    future.current = [];
    put(key, v);
  }, [put]);
  const step = useCallback((from, to) => {
    const e = from.current.at(-1);
    if (!e || isBusy(cur.current)) return;
    from.current = from.current.slice(0, -1);
    to.current = [...to.current, { key: e.key, v: cur.current[e.key], tag: "", at: 0 }];
    put(e.key, e.v);
  }, [put]);
  const undo = useCallback(() => step(past, future), [step]);
  const redo = useCallback(() => step(future, past), [step]);

  const job = useCallback(async (path, body = {}) => {
    try {
      await flush();
      await api.post(`${url}/${path}`, body);
      write((x) => ({ ...x, status: "queued", stage: "", progress: 0, elapsed: 0, message: "Đang chờ tới lượt", error: "" }));
    } catch (e) { toast(e.message); }
  }, [url, flush, write, toast]);
  const cancel = useCallback(() => api.post(`${url}/cancel`).catch((e) => toast(e.message)), [url, toast]);

  return { p, cur, url, gone, saved, locked, can, change, put, undo, redo, flush, job, cancel };
}
