"""API, hàng đợi công việc, LLM, cài đặt, tải từ link."""
import json
import queue
import threading
import time

import pytest

from app import chatgpt, claude_code, config, db, fetch, jobs, llm, media, render, translate
from tests.conftest import seg

KEY = "test-key-123456"


def until(ok, sec=5):
    end = time.time() + sec
    while time.time() < end:
        if ok():
            return
        time.sleep(.02)
    raise AssertionError("đợi quá lâu")


# ---------- cắt, phụ đề ----------

def test_cuts_and_shift():
    cuts = render.clean_cuts([(5, 7), (1, 2), (6, 8), (9, 9.001)], 10)
    assert cuts == [[1, 2], [5, 8]]
    assert [render.shift(t, cuts) for t in (0, 1.5, 3, 6, 10)] == [0, 1, 2, 4, 6]
    out = render.shift_segments([seg(1, 1.1, 1.9), seg(2, 4, 9)], cuts)
    assert len(out) == 1 and out[0]["start"] == 3 and out[0]["end"] == 5


def test_subtitle_formats():
    assert render.srt([seg(1, 1.9996, 3661.5)]) == "1\n00:00:02,000 --> 01:01:01,500\nXin chào\n\n"
    p = {"segments": [seg(1, 0, 1, vi="a{\\b1}b\nc")], "style": db.DEFAULT_STYLE, "voice": config.DEFAULT_VOICE, "canvas": config.DEFAULT_CANVAS, "info": {"width": 1080, "height": 1920}}
    a = render.ass(p)
    line = a.strip().splitlines()[-1]
    assert "\\N" in line and "{\\b1}" not in line and "\\{" in line
    for on, shown in ((True, False), (False, True)):  # chỉ ẩn phụ đề khi đang bật thuyết minh
        assert ("Dialogue" in render.ass({**p, "voice": {**p["voice"], "on": on, "subs": False}})) == shown


# ---------- LLM ----------

def test_parse_json_variants():
    assert llm.parse_json('<think>{"x":1}</think>```json\n{"items":[]}\n```') == {"items": []}
    for bad in ("", "không", "{hỏng}", "[1]"):
        with pytest.raises(llm.BadOutput):
            llm.parse_json(bad)


def cfg(url, **k):
    return {"id": "custom", "kind": "openai", "name": "Mock", "base_url": url, "api_key": KEY, "model": "mock-a", **k}


def test_translate_retries_missing_and_rate_limit(mock):
    segs, got = [seg(i, i, i + 1, vi="") for i in range(1, 91)], {}
    ctx = translate.build_context(cfg(mock), segs)
    assert ctx["glossary"] == "李明 = Lý Minh"
    assert translate.translate(cfg(mock), segs, set(range(1, 91)), ctx, lambda g, _: got.update(g)) == []
    assert set(got) == set(range(1, 91))
    with pytest.raises(llm.LLMError, match="API key không đúng"):
        llm.ask_json(cfg(mock, api_key="sai"), "s", "u", {})
    assert llm.list_models(cfg(mock)) == ["mock-a", "mock-b"]


def test_long_script_is_translated_in_parallel_lanes(monkeypatch):
    now, peak, seen, lock = [0], [0], [], threading.Lock()

    def ask(_, __, prompt, ___, stop):
        items = json.loads(prompt.split("Dịch các câu sau:\n")[1])
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
            seen.append((items[0]["id"], "→ dịch" in prompt))
        time.sleep(.05)
        with lock:
            now[0] -= 1
        return {"items": [{"id": i["id"], "vi": f"dịch {i['id']}"} for i in items]}

    monkeypatch.setattr(llm, "ask_json", ask)
    segs, got, progress = [seg(i, i, i + 1, vi="") for i in range(1, 401)], {}, []
    assert translate.translate({}, segs, set(range(1, 401)), {}, lambda g, p: (got.update(g), progress.append(p))) == []
    assert len(got) == 400 and peak[0] == 3 and progress == sorted(progress) and progress[-1] == 1
    assert sum(not known for _, known in seen) == 3  # chỉ lô đầu của mỗi đoạn là chưa thấy câu dịch trước nó


def test_one_failing_lane_stops_the_others(monkeypatch):
    def ask(_, __, prompt, ___, stop):
        if '"id": 1,' in prompt:
            raise llm.LLMError("hết hạn mức")
        assert stop.wait(5)  # hai đoạn kia phải được báo dừng ngay, không chạy hết
        raise media.Cancelled()

    monkeypatch.setattr(llm, "ask_json", ask)
    t = time.time()
    with pytest.raises(llm.LLMError, match="hết hạn mức"):
        translate.translate({}, [seg(i, i, i + 1, vi="") for i in range(1, 401)], set(range(1, 401)), {}, lambda *_: None)
    assert time.time() - t < 2


def test_accept_rejects_foreign_and_bad_items():
    d = {"items": [{"id": 1, "vi": " a  b "}, {"id": 9, "vi": "x"}, {"id": 2, "vi": ""}, {"id": "z"}, None]}
    assert translate._accept(d, {1, 2}) == {1: "a b"}


def fake_claude(tmp_path, monkeypatch, reply, rc=0, sleep=0):
    f = tmp_path / "claude"
    f.write_text(f"""#!/usr/bin/env python3
import json, os, sys, time
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro", "email": "bi-mat@x.vn"}})); sys.exit()
time.sleep({sleep})
bad = [k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE"))]
assert not bad and sys.argv[sys.argv.index("--tools") + 1] == "" and "câu hỏi" in sys.stdin.read()
print({json.dumps(json.dumps(reply))}); sys.exit({rc})
""")
    f.chmod(0o755)
    monkeypatch.setattr(claude_code, "_bin", lambda: str(f))
    monkeypatch.setattr(claude_code, "_cache", None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "khong-duoc-dung")
    monkeypatch.setenv("CLAUDECODE", "1")


def test_claude_plan(client, tmp_path, monkeypatch):
    assert not client.get("/api/settings").json()["ready"]
    fake_claude(tmp_path, monkeypatch, {"is_error": False, "structured_output": {"items": []}})
    r = client.get("/api/settings?refresh=true")
    assert r.json()["ready"] and r.json()["claude_code"]["plan"] == "Pro" and "bi-mat" not in r.text
    c = config.active_llm()
    assert llm.ask_json(c, "s", "câu hỏi", {}) == {"items": []}
    fake_claude(tmp_path, monkeypatch, {"is_error": True, "subtype": "success", "api_error_status": 429, "result": "usage limit"}, rc=1)
    with pytest.raises(llm.LLMError, match="giới hạn"):
        llm.ask_json(c, "s", "câu hỏi", {})
    fake_claude(tmp_path, monkeypatch, {"is_error": False, "result": "từ chối"})
    with pytest.raises(llm.BadOutput):
        llm.ask_json(c, "s", "câu hỏi", {})
    fake_claude(tmp_path, monkeypatch, {}, sleep=30)
    ev, t = threading.Event(), time.time()
    threading.Timer(.5, ev.set).start()
    with pytest.raises(media.Cancelled):
        llm.ask_json(c, "s", "câu hỏi", {}, ev)
    assert time.time() - t < 4


def fake_codex(tmp_path, monkeypatch, events=(), rc=0, sleep=0, kind="chatgpt"):
    f = tmp_path / "codex"
    f.write_text(f"""#!/usr/bin/env python3
import json, os, sys, time
assert not [k for k in os.environ if k.startswith("OPENAI_") or k == "CODEX_API_KEY"]
if sys.argv[1] == "app-server":
    says = {{"account/read": {{"account": {{"type": {kind!r}, "email": "bi-mat@x.vn", "planType": "go"}}}},
            "account/rateLimits/read": {{"rateLimits": {{"primary": {{"usedPercent": 12, "resetsAt": 5}}, "secondary": {{"usedPercent": 40, "resetsAt": 9}}}}}},
            "model/list": {{"data": [{{"model": "gpt-x", "displayName": "GPT-X"}}, {{"model": "an", "hidden": True}}]}}}}
    for line in sys.stdin:
        d = json.loads(line)
        if d["method"] in says: print(json.dumps({{"method": "lung-tung"}})); print(json.dumps({{"id": d["id"], "result": says[d["method"]]}}), flush=True)
    sys.exit()
time.sleep({sleep})
a = sys.argv
opt = lambda k: a[a.index(k) + 1]
assert opt("-s") == "read-only" and "features.shell_tool=false" in a and "--ignore-user-config" in a and "--ephemeral" in a and a[-1] == "-"
rules = next(x for x in a if x.startswith("model_instructions_file=")).split("=", 1)[1]
assert open(json.loads(rules)).read() == "luật" and json.load(open(opt("--output-schema"))) == {{"type": "object"}} and "câu hỏi" in sys.stdin.read()
assert not os.listdir(opt("-C")) and ("-m" in a) == ("gpt-x" in a)
for e in json.loads({json.dumps(json.dumps(list(events)))}): print(json.dumps(e))
sys.exit({rc})
""")
    f.chmod(0o755)
    monkeypatch.setattr(chatgpt, "_bin", lambda: str(f))
    monkeypatch.setattr(chatgpt, "_cache", None)
    monkeypatch.setenv("OPENAI_API_KEY", "khong-duoc-dung")
    monkeypatch.setenv("CODEX_API_KEY", "khong-duoc-dung")


def test_chatgpt_plan(client, tmp_path, monkeypatch):
    say = lambda text: [{"type": "item.completed", "item": {"type": "error", "message": "nhắc nhở"}},  # noqa: E731
                        {"type": "item.completed", "item": {"type": "agent_message", "text": text}}, {"type": "turn.completed"}]
    ask = lambda model="auto", ev=None: llm.ask_json({**config.active_llm(), "model": model}, "luật", "câu hỏi", {"type": "object"}, ev)  # noqa: E731
    r = client.put("/api/settings", json={"provider": "chatgpt"}).json()
    assert not r["ready"] and not r["chatgpt"]["installed"]
    fake_codex(tmp_path, monkeypatch, say('{"items": []}'))
    r = client.get("/api/settings?refresh=true")
    assert r.json()["ready"] and "bi-mat" not in r.text and r.json()["chatgpt"] == {
        "installed": True, "logged_in": True, "plan": "Go", "used": 40, "resets": 9, "models": [{"id": "auto", "name": ""}, {"id": "gpt-x", "name": "GPT-X"}]}
    assert ask() == {"items": []} and ask("gpt-x") == {"items": []}
    for why, seen in (("You've hit your usage limit.", "giới hạn của gói ChatGPT"), ("401 Unauthorized", "đăng nhập lại"), ("model gone", "Codex báo lỗi: model gone")):
        fake_codex(tmp_path, monkeypatch, [{"type": "turn.failed", "error": {"message": why}}], rc=1)
        with pytest.raises(llm.LLMError, match=seen):
            ask()
    fake_codex(tmp_path, monkeypatch, [{"type": "turn.completed"}])
    with pytest.raises(llm.BadOutput):
        ask()
    fake_codex(tmp_path, monkeypatch, sleep=30)
    ev, t = threading.Event(), time.time()
    threading.Timer(.5, ev.set).start()
    with pytest.raises(media.Cancelled):
        ask(ev=ev)
    assert time.time() - t < 4


def test_codex_with_an_api_key_is_never_used(client, tmp_path, monkeypatch):
    fake_codex(tmp_path, monkeypatch, kind="apiKey")
    assert not client.put("/api/settings", json={"provider": "chatgpt"}).json()["ready"]
    with pytest.raises(llm.LLMError, match="codex login"):
        llm.ask_json(config.active_llm(), "luật", "câu hỏi", {"type": "object"})


# ---------- hàng đợi ----------

@pytest.fixture()
def steps(data, monkeypatch):
    """Hàng đợi thật, nhưng mỗi bước là hàm giả: steps(tên, bước_sau=..., wait=giây chờ, fail=lỗi)."""
    made, ran = {}, []

    def step(name, then=None, wait=0, fail=None):
        def run(pid, rep, ev, **opt):
            rep.stage(name, "đang chạy")
            ran.append((pid, name, opt))
            if wait and ev.wait(wait):
                raise media.Cancelled()
            if fail:
                raise fail
            return then
        made[name] = run

    monkeypatch.setattr(jobs, "KINDS", made)
    monkeypatch.setattr(jobs, "_queues", {k: queue.Queue() for k in jobs._queues})
    for q in jobs._queues.values():
        threading.Thread(target=jobs._loop, args=(q,), daemon=True).start()
    step.ran = ran
    return step


def add(pid):
    config.PROJECTS.joinpath(pid).mkdir(parents=True)
    db.create(pid, pid, "source.mp4", {"duration": 5})
    return lambda: db.get(pid)["status"]


def test_steps_run_one_after_another(steps):
    steps("analyze", then=("translate", {"auto": True}), wait=.5)  # đủ lâu để lần bấm thứ hai tới lúc còn đang chạy
    steps("translate", then=("render", {}))
    steps("render")
    a = add("a")
    assert jobs.start("a", "analyze", source="auto") and not jobs.start("a", "render")
    until(lambda: a() == "ready")
    assert steps.ran == [("a", "analyze", {"source": "auto"}), ("a", "translate", {"auto": True}), ("a", "render", {})]
    assert db.get("a")["job"] == {} and "a" not in jobs._cancels


def test_export_does_not_wait_for_other_videos(steps):
    steps("analyze", wait=30)
    steps("render")
    a, b = add("a"), add("b")
    jobs.start("a", "analyze")
    jobs.start("b", "render")
    until(lambda: a() == "running" and b() == "ready")
    jobs.cancel("a")
    until(lambda: a() == "cancelled")


def test_cancel_waiting_job_is_instant_and_can_be_retried(steps, client):
    steps("analyze", wait=30)
    a, b = add("aaaaaaaaaaaa"), add("bbbbbbbbbbbb")
    jobs.start("aaaaaaaaaaaa", "analyze")
    until(lambda: a() == "running")
    jobs.start("bbbbbbbbbbbb", "analyze", source="ocr")
    client.post("/api/projects/bbbbbbbbbbbb/cancel")
    assert b() == "cancelled"  # không phải đợi video a xong
    steps("analyze")
    assert client.get("/api/projects/bbbbbbbbbbbb/status").json()["can_retry"]
    assert client.post("/api/projects/bbbbbbbbbbbb/retry").status_code == 200 and b() == "queued"
    client.post("/api/projects/aaaaaaaaaaaa/cancel")
    until(lambda: a() == "cancelled" and b() == "ready")
    assert [r for r in steps.ran if r[0][0] == "b"] == [("bbbbbbbbbbbb", "analyze", {"source": "ocr"})]
    assert client.post("/api/projects/bbbbbbbbbbbb/retry").status_code == 409  # xong rồi thì không có gì để chạy lại


def test_cancel_between_two_steps_does_not_hang(steps, monkeypatch):
    steps("translate")
    a = add("a")
    ev = threading.Event()
    steps("analyze", then=("translate", {}))
    real = jobs._put

    def put(pid, kind, opt, e=None):  # bấm Dừng đúng lúc đang chuyển bước
        if kind == "translate":
            e.set()
        real(pid, kind, opt, e)
        if kind == "translate":
            ev.set()

    monkeypatch.setattr(jobs, "_put", put)
    jobs.start("a", "analyze")
    assert ev.wait(5)
    until(lambda: a() == "cancelled")
    assert [r[1] for r in steps.ran] == ["analyze"]


def test_failed_step_keeps_its_job(steps):
    steps("translate", fail=llm.LLMError("Đã chạm giới hạn"))
    a = add("a")
    jobs.start("a", "translate", auto=True)
    until(lambda: a() == "error")
    p = db.get("a")
    assert p["error"] == "Đã chạm giới hạn" and p["job"] == {"kind": "translate", "opt": {"auto": True}}


def test_unfinished_jobs_resume_once_after_restart(steps):
    steps("render")
    a, b = add("a"), add("b")
    db.update("a", status="running", stage="render", job={"kind": "render", "opt": {}})
    db.update("b", status="running", stage="render", job={"kind": "render", "opt": {}, "tries": 1})  # đã làm app sập một lần
    jobs.resume()
    until(lambda: a() == "ready")
    assert b() == "error" and [r[0] for r in steps.ran] == ["a"]


def test_auto_render_after_translation(data, mock):
    config.update({"provider": "custom", "base_url": mock, "api_key": KEY, "model": "mock-a"})
    add("a")
    db.update("a", segments=[seg(i, i, i + 1, vi="") for i in range(1, 6)])
    run = lambda **k: jobs._translate("a", jobs.Reporter("a"), threading.Event(), **k)
    assert run(ids=[1, 2], auto=True) is None  # chưa bật
    config.update({"auto_render": True})
    assert run(ids=[3]) is None  # người dùng tự bấm dịch thì không tự xuất
    assert run(auto=True) == ("render", {}) and db.get("a")["done"] == 5


def test_together_reports_and_stops(data):
    with pytest.raises(media.MediaError, match="hỏng"):
        def bad(_):
            raise media.MediaError("hỏng")
        media.together([bad, lambda stop: stop.wait(9)])
    assert media.together([lambda _: 1, lambda _: 2]) == [1, 2]


# ---------- cài đặt ----------

def test_key_never_leaves_server_and_is_dropped_on_url_change(client, data):
    r = client.put("/api/settings", json={"provider": "custom", "base_url": "http://a/v1", "api_key": KEY, "model": "m"})
    assert r.status_code == 200 and KEY not in r.text and r.json()["ready"]
    assert (data / "settings.json").stat().st_mode & 0o777 == 0o600
    client.put("/api/settings", json={"provider": "custom", "base_url": "http://a/v1", "model": "m2"})
    assert config.active_llm()["api_key"] == KEY
    client.put("/api/settings", json={"provider": "custom", "base_url": "http://b/v1"})
    assert config.active_llm()["api_key"] == ""


def test_saved_style_is_used_for_new_videos(client):
    st = {**db.DEFAULT_STYLE, "color": "#ffe14d", "size": 5}
    assert client.put("/api/settings", json={"style": st, "auto_render": True}).json()["auto_render"] is True
    assert client.put("/api/settings", json={"style": {**st, "color": "đỏ"}}).status_code == 422
    assert db.create("a", "a", "", {})["style"] == st


def test_export_goes_stale_only_after_edits_that_change_it(client):
    pid = "0123456789ab"
    db.create(pid, "a", "a.mp4", {"duration": 5})
    db.update(pid, status="ready", segments=[seg(1, 0, 1)])
    jobs.folder(pid).mkdir(parents=True)
    (jobs.folder(pid) / "output.mp4").write_bytes(b"x")
    db.update(pid, output_at=time.time())
    edit = lambda **body: client.patch(f"/api/projects/{pid}", json=body).json()["stale"]
    assert not edit(name="tên mới") and not edit(context={"summary": "x", "glossary": ""})
    assert edit(segments=[seg(1, 0, 1, vi="câu đã sửa")]) and client.get(f"/api/projects/{pid}").json()["stale"]


def test_foreign_origin_and_host_blocked(client):
    assert client.put("/api/settings", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/projects", headers={"Host": "evil.example"}).status_code == 400
    assert client.put("/api/settings", json={"model": "x"}, headers={"Origin": "http://testserver"}).status_code == 200


def test_old_database_is_upgraded(data):
    with db._conn() as c:
        for col in ("job", "stage_at", "edited_at", "total", "done"):
            c.execute(f"ALTER TABLE projects DROP COLUMN {col}")
        c.execute("INSERT INTO projects(id,name,source,created,segments) VALUES('cu','Cũ','s.mp4',1,?)",
                  (json.dumps([seg(1, 0, 1), seg(2, 1, 2, vi=" ")]),))
    db.init()
    p = db.get("cu", light=True)
    assert (p["total"], p["done"], p["job"]) == (2, 1, {}) and "segments" not in p and db.list_all() == [p]


# ---------- tải từ link ----------

def test_links_from_share_text():
    t = "7.43 复制打开抖音，看看【小明的作品】https://v.douyin.com/iAbC123/ 复制此链接，打开Dou音搜索！ https://b23.tv/xyz，好看 http://127.0.0.1:8765/api http://nas.local/a http://[::1]/ file:///etc/passwd https://v.douyin.com/iAbC123/"
    assert fetch.links(t) == ["https://v.douyin.com/iAbC123/", "https://b23.tv/xyz"]


def test_cookies_merge_by_site_and_stay_private(client, data):
    row = lambda d, n, v: "\t".join([d, "TRUE", "/", "TRUE", "0", n, v])
    assert client.put("/api/cookies", content=b"linh tinh").status_code == 422
    client.put("/api/cookies", content=(row(".douyin.com", "a", "cu") + "\n" + row(".sina.com.cn", "b", "giu")).encode())
    r = client.put("/api/cookies", content=("# c\n#HttpOnly_" + row(".www.douyin.com", "a", "BIMAT") + "\n" + row("a.sohu.com.cn", "c", "moi")).encode())
    assert r.json() == {"cookie_sites": ["douyin.com", "sina.com.cn", "sohu.com.cn"]} and "BIMAT" not in client.get("/api/settings").text
    f = data / "cookies.txt"
    assert "giu" in f.read_text() and "cu" not in f.read_text().split() and f.stat().st_mode & 0o777 == 0o600
    assert client.delete("/api/cookies").json() == {"cookie_sites": []} and not f.exists()


def test_link_project_waits_for_file(client):
    assert client.post("/api/links", json={"text": "không có gì"}).status_code == 422
    pid = client.post("/api/links", json={"text": "https://example.com/v"}).json()[0]["id"]
    db.update(pid, status="error")
    for m, path in (("post", "render"), ("get", "video"), ("get", "srt"), ("get", "frame")):
        assert getattr(client, m)(f"/api/projects/{pid}/{path}").status_code in (404, 409), path
    assert client.post(f"/api/projects/{pid}/analyze", json={}).status_code == 409
    assert client.post(f"/api/projects/{pid}/retry").status_code == 200 and db.get(pid)["job"]["kind"] == "download"
    assert "cookie" in fetch._explain("ERROR: Fresh cookies are needed", "https://www.douyin.com/x")


def test_worker_explains_its_own_errors(data, tmp_path, monkeypatch):
    (tmp_path / "hong.py").write_text('import sys\nprint(\'{"p": 0.5, "msg": "nửa đường"}\')\nprint("linh tinh", file=sys.stderr)\n'
                                      'if len(sys.argv) > 1:\n    print(\'{"error": "Mất mạng rồi"}\')\nsys.exit(1)\n', "utf-8")
    monkeypatch.setattr(jobs, "_gpu_env", lambda: {"PYTHONPATH": str(tmp_path)})
    seen = []
    with pytest.raises(media.MediaError, match="^Mất mạng rồi$"):
        jobs._worker_cmd("hong", ["x"], lambda *a: seen.append(a), None)
    with pytest.raises(media.MediaError, match="linh tinh"):
        jobs._worker_cmd("hong", [], lambda *a: seen.append(a), None)
    assert seen == [(.5, "nửa đường")] * 2
