import { BatteryFull, Bell, Bookmark, Compass, Ellipsis, Forward, Heart, House, Maximize, MessageCircleMore, Music2, Plus, Search, ShoppingBag, Signal, SquarePlus, TvMinimalPlay, User, UserRoundCheck, Wifi } from "lucide-react";
import { SCREENS } from "./canvas";

/** Đổi số đo trên màn hình thật ra đơn vị co giãn theo khung xem trước. */
const ruler = (view) => {
  const u = (n) => (typeof n === "number" ? `${(n / SCREENS[view][0]) * 100}cqw` : n);
  return [u, (o) => ({ position: "absolute", ...Object.fromEntries(Object.entries(o).map(([k, v]) => [k, u(v)])) })];
};
const SIDE = [[Heart, "12,5K"], [MessageCircleMore, "346"], [Bookmark, "1.208"], [Forward, "879"]];
const NAME = "Kênh của bạn";

/** Những gì TikTok trên điện thoại đè lên video. seat: chỗ của video, wide: video ngang. */
export function Phone({ caption, seat: [, top, , high], wide }) {
  const [u, at] = ruler("phone"), icon = (n) => ({ width: u(n), height: u(n) });
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 text-white" style={{ textShadow: `0 ${u(1)} ${u(3)} rgb(0 0 0 / .45)` }}>
      <div style={at({ left: 0, right: 0, top: 500, height: 261, background: "linear-gradient(transparent, rgb(0 0 0 / .45))" })} />
      <span style={at({ left: 38, top: 15, fontSize: 16, fontWeight: "600" })}>9:41</span>
      <span style={at({ left: 132, top: 11, width: 126, height: 35, borderRadius: 18, background: "#000" })} />
      <span className="flex items-center" style={at({ right: 26, top: 18, gap: 5 })}><Signal style={icon(17)} /><Wifi style={icon(17)} /><BatteryFull style={icon(24)} /></span>
      <TvMinimalPlay style={at({ left: 14, top: 63, width: 25, height: 25 })} />
      <span className="flex justify-center" style={at({ left: 0, right: 0, top: 64, gap: 20, fontSize: 16, fontWeight: "600" })}>
        <span className="opacity-65">Đã follow</span><span className="relative">Đề xuất<i style={at({ left: "25%", right: "25%", bottom: -5, height: 3, borderRadius: 2, background: "#fff" })} /></span>
      </span>
      <Search style={at({ right: 14, top: 63, width: 25, height: 25 })} />
      {wide && <span className="flex items-center justify-center" style={at({ left: 125, top: top + high + 14, width: 140, height: 32, gap: 6, borderRadius: 16, fontSize: 13, fontWeight: "600", background: "rgb(255 255 255 / .16)" })}><Maximize style={icon(14)} /> Toàn màn hình</span>}

      <span className="grid place-items-center" style={at({ right: 9, top: 384, width: 48, height: 48, borderRadius: 24, background: "#6b6660", border: `${u(1.5)} solid #fff` })}><User style={icon(26)} /></span>
      <span className="grid place-items-center" style={at({ right: 22, top: 420, width: 22, height: 22, borderRadius: 11, background: "#fe2c55" })}><Plus strokeWidth={3} style={icon(14)} /></span>
      {SIDE.map(([Icon, n], i) => (
        <span key={n} className="flex flex-col items-center" style={at({ right: 5, width: 56, top: 455 + i * 62, fontSize: 12, fontWeight: "600", lineHeight: 16 })}><Icon className="fill-current" strokeWidth={Icon === MessageCircleMore ? 0 : 1.5} style={icon(34)} />{Icon === MessageCircleMore && <Ellipsis strokeWidth={3.5} color="#333" style={{ ...at({ top: 9 }), ...icon(16) }} />}{n}</span>))}
      <span className="grid place-items-center" style={at({ right: 11, top: 706, width: 43, height: 43, borderRadius: 22, background: "#222", border: `${u(8)} solid #111` })}><Music2 style={icon(14)} /></span>

      <div style={at({ left: 12, width: 295, bottom: 844 - 751, fontSize: 14.5, lineHeight: 19 })}>
        <b className="block font-semibold" style={{ fontSize: u(16), marginBottom: u(4) }}>{NAME}</b>
        <span className="line-clamp-2">{caption}</span>
        <span className="flex items-center" style={{ gap: u(5), marginTop: u(5), fontSize: u(13.5) }}><Music2 style={icon(13)} /> âm thanh gốc - {NAME}</span>
      </div>
      <i style={at({ left: 0, right: 0, top: 759, height: 2, background: "rgb(255 255 255 / .3)" })} />
      <div className="grid grid-cols-5 bg-black" style={{ ...at({ left: 0, right: 0, bottom: 0, height: 83, paddingTop: 8, fontSize: 10, lineHeight: 14 }), textShadow: "none" }}>
        {[[House, "Trang chủ"], [ShoppingBag, "Cửa hàng"], [Plus], [Bell, "Hộp thư"], [User, "Hồ sơ"]].map(([Icon, name], i) => (
          <span key={i} className={`flex flex-col items-center ${i ? "text-white/65" : ""}`} style={{ gap: u(2) }}>
            {name ? <><Icon className={i ? "" : "fill-current"} style={icon(24)} />{name}</> : <span className="grid place-items-center bg-white text-black" style={{ width: u(45), height: u(29), borderRadius: u(8), marginTop: u(3) }}><Icon strokeWidth={3} style={icon(18)} /></span>}
          </span>))}
      </div>
      <i style={at({ left: 128, width: 134, bottom: 8, height: 5, borderRadius: 3, background: "#fff" })} />
      <i className="shadow-[inset_0_0_0_2px_var(--color-ink-600)]" style={at({ left: 0, right: 0, top: 0, bottom: 0, borderRadius: 45 })} />
    </div>
  );
}

const MENU = [[House, "Đề xuất"], [Compass, "Khám phá"], [UserRoundCheck, "Đã follow"], [TvMinimalPlay, "LIVE"], [SquarePlus, "Tải lên"], [User, "Hồ sơ"], [Ellipsis, "Thêm"]];

/** Trang tiktok.com mở trên máy tính, màn hình 1440x900. */
export function Desktop({ caption, seat: [left, top, wide, high] }) {
  const [u, at] = ruler("pc"), icon = (n) => ({ width: u(n), height: u(n) }), low = top + high;
  const col = high > 432 ? low - 432 : 260; // cột nút thẳng với đáy video; video thấp thì nằm giữa màn hình
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 text-[#161823]">
      <b style={at({ left: 24, top: 14, fontSize: 27, fontWeight: "800", letterSpacing: "-.03em" })}>TikTok</b>
      <span className="flex items-center text-[#888]" style={at({ left: 16, top: 64, width: 208, height: 40, borderRadius: 20, paddingLeft: 12, gap: 10, background: "#f1f1f2", fontSize: 15 })}><Search style={icon(18)} /> Tìm kiếm</span>
      {MENU.map(([Icon, name], i) => <span key={name} className="flex items-center" style={at({ left: 24, top: 124 + i * 44, height: 24, gap: 16, fontSize: 16.5, fontWeight: "600" })}><Icon style={icon(23)} /> {name}</span>)}
      <i style={at({ left: 24, width: 192, top: 440, height: 1, background: "#e3e3e4" })} />

      <div className="overflow-hidden text-white" style={at({ left, top, width: wide, height: high, borderRadius: 16 })}>
        <div style={at({ left: 0, right: 0, bottom: 0, height: Math.min(180, high / 2), background: "linear-gradient(transparent, rgb(0 0 0 / .55))" })} />
        <span style={at({ left: 12, bottom: 46, fontSize: 17, fontWeight: "600" })}>{NAME} <span className="font-normal text-white/60">· vừa xong</span></span>
        <span className="flex" style={at({ left: 12, right: 18, bottom: 15, gap: 12, fontSize: 14.5 })}><span className="min-w-0 flex-1 truncate">{caption}</span><b className="font-semibold">thêm</b></span>
        <i style={at({ left: 0, right: 0, bottom: 0, height: 4, background: "rgb(255 255 255 / .35)" })} />
      </div>
      <span className="grid place-items-center text-white" style={at({ left: left + wide + 17, top: col, width: 48, height: 48, borderRadius: 24, background: "#b9b6b1" })}><User style={icon(26)} /></span>
      <span className="grid place-items-center text-white" style={at({ left: left + wide + 29, top: col + 36, width: 24, height: 24, borderRadius: 12, background: "#fe2c55" })}><Plus strokeWidth={3} style={icon(15)} /></span>
      {SIDE.map(([Icon, n], i) => <span key={n} className="flex flex-col items-center" style={at({ left: left + wide + 17, width: 48, top: col + 76 + i * 78, gap: 5, fontSize: 12.5, fontWeight: "600", color: "#53545b" })}><span className="grid place-items-center text-[#161823]" style={{ ...icon(48), borderRadius: u(24), background: "#f1f1f2" }}><Icon className="fill-current" style={icon(21)} /></span>{n}</span>)}

      <div className="border-l border-[#e3e3e4]" style={at({ left: 1055, right: 0, top: 0, bottom: 0 })}>
        <span style={at({ left: 66, top: 19, fontSize: 15.5, color: "#75767b" })}>Bình luận</span><b style={at({ left: 201, top: 19, fontSize: 15.5, fontWeight: "600" })}>Bạn có thể thích</b>
        <i style={at({ left: 167, width: 185, top: 50, height: 2, background: "#161823" })} />
        {[0, 1, 2, 3, 4, 5].map((i) => <i key={i} style={at({ left: 16 + (i % 2) * 161, top: 92 + (i >> 1) * 218, width: 147, height: 202, background: "#efeff0" })} />)}
      </div>
    </div>
  );
}
