import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

/** Giây t của video gốc nằm ở đâu sau khi cắt, chưa tính tốc độ. */
export function afterCuts(t, cuts) {
  let out = t, end = 0;
  for (const [a, b] of cuts) { // đã xếp theo giờ, có thể chồng lên nhau
    if (a >= t) break;
    out -= Math.max(0, Math.min(t, b) - Math.max(a, end));
    end = Math.max(end, b);
  }
  return out;
}
/** Tiếng gốc còn bao nhiêu phần ở giây t, đúng như đường âm lượng lúc xuất. */
function level(t, { quiet, fade: [down, up] }, low) {
  const r = quiet.find(([a, b]) => t > a - down && t < b + up);
  return r ? low + (1 - low) * Math.max(0, (r[0] - t) / down, (t - r[1]) / up) : 1;
}

function useAudio(src) {
  const ref = useRef(null);
  ref.current ??= new Audio();
  useEffect(() => {
    const a = ref.current;
    if (src) a.src = src;
    return () => { a.pause(); a.removeAttribute("src"); a.load(); };
  }, [src]);
  return ref.current;
}

/** Phát video với tốc độ, giọng đọc và nhạc nền đã chọn, nghe như bản xuất. Trả về giờ đọc từng câu, hoặc null nếu chưa có giọng đọc. */
export function useSound(p, url, video, muted, raw) {
  const [plan, setPlan] = useState(null);
  const at = p?.voice_at, on = !!p?.voice.on, loaded = !!p?.info.duration, now = useRef(null);
  const voice = useAudio(on && at ? `${url}/voice.m4a?v=${at}` : ""), tune = useAudio(p?.music?.on ? `/api/music/${p.music.track}` : "");
  now.current = { p, plan, muted, raw };
  useEffect(() => {
    setPlan(null);
    if (!at) return;
    let stop = false;
    api.get(`${url}/voice`).then((d) => !stop && setPlan(d), () => {});
    return () => { stop = true; };
  }, [url, at]);
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    let id = 0;
    const follow = (a, live, t, rate, volume, slack) => {
      a.volume = volume;
      a.muted = now.current.muted;
      if (live && !v.paused && !v.seeking && v.readyState > 2 && t < a.duration) {
        if (a.playbackRate !== rate) a.playbackRate = rate;
        if (Math.abs(a.currentTime - t) > slack) a.currentTime = t;
        if (a.paused) a.play().catch(() => {});
      } else a.pause();
    };
    const sync = () => {
      cancelAnimationFrame(id);
      const { p, plan, raw } = now.current, rate = (!raw && p.rate) || 1, music = p.music ?? { source: 1 };
      const speak = p.voice.on && plan && !raw, made = plan?.rate ?? 1; // giọng đọc xếp giờ theo tốc độ lúc tạo; vừa kéo tốc độ khác thì cho nó chạy theo
      const gain = music.on && !raw ? music.volume * (speak && plan.level || 0.14) * 10 : 0; // như music_gain lúc xuất
      const top = Math.max(1, speak ? p.voice.volume : 0, gain); // trình duyệt không cho to quá 1 nên hạ tất cả xuống theo tỉ lệ
      const t = afterCuts(v.currentTime, p.cuts), out = t / rate, end = afterCuts(p.info.duration, p.cuts) / rate, loop = tune.duration - Math.min(3, tune.duration / 4); // nối vòng như music.fill
      if (v.playbackRate !== rate) v.playbackRate = rate;
      v.volume = raw ? 1 : (music.source * (speak ? level(t / made, plan, p.voice.original) : 1)) / top;
      follow(voice, speak, t / made, rate / made, speak ? p.voice.volume / top : 0, 0.12);
      follow(tune, gain, out % loop, 1, (gain / top) * Math.max(0, Math.min(1, (out * 4) / Math.min(4, end), (end - out) / Math.min(3, end / 3))), 0.3);
      if (!v.paused) id = requestAnimationFrame(sync);
    };
    const events = ["play", "pause", "seeking", "waiting", "timeupdate"]; // timeupdate vẫn chạy khi thẻ trình duyệt bị che
    events.forEach((e) => v.addEventListener(e, sync));
    sync();
    return () => { cancelAnimationFrame(id); events.forEach((e) => v.removeEventListener(e, sync)); };
  }, [loaded, video, voice, tune]);
  return on ? plan : null;
}

/** Nghe thử một file: [đang nghe cái nào, nghe hoặc dừng, dừng]. Video và nghe thử không phát cùng lúc. */
export function useSample(video) {
  const [heard, setHeard] = useState(""), player = useRef(null);
  const stop = useCallback(() => { player.current?.pause(); player.current = null; setHeard(""); }, []);
  useEffect(() => {
    const v = video.current;
    v?.addEventListener("play", stop);
    return () => { v?.removeEventListener("play", stop); player.current?.pause(); };
  }, [video, stop]);
  const listen = (id, src) => {
    stop();
    if (id === heard) return;
    video.current?.pause();
    const a = player.current = new Audio(src);
    a.onended = stop;
    a.play().then(() => player.current === a && setHeard(id), () => {});
  };
  return [heard, listen, stop];
}
