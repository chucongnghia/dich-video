import subprocess
import threading
from http.server import ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import chatgpt, claude_code, config, db, jobs, main
from tests import mock_llm


@pytest.fixture()
def data(tmp_path, monkeypatch):
    d = tmp_path / "dữ liệu: có 'dấu'"  # đường dẫn khó để thử escape của ffmpeg
    monkeypatch.setattr(config, "DATA", d)
    monkeypatch.setattr(config, "PROJECTS", d / "projects")
    monkeypatch.setattr(config, "MODELS", d / "models")
    monkeypatch.setattr(config, "SETTINGS", d / "settings.json")
    monkeypatch.setattr(claude_code, "_bin", lambda: None)  # không gọi Claude thật khi kiểm thử
    monkeypatch.setattr(claude_code, "_cache", None)
    monkeypatch.setattr(chatgpt, "_bin", lambda: None)
    monkeypatch.setattr(chatgpt, "_cache", None)
    db.init()
    return d


@pytest.fixture()
def mock():
    mock_llm.state.update(calls=0, drop_once=True)
    s = ThreadingHTTPServer(("127.0.0.1", 0), mock_llm.H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/v1"
    s.shutdown()


@pytest.fixture()
def client(data, monkeypatch):
    monkeypatch.setattr(jobs, "run_worker", lambda: None)
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    f = tmp_path_factory.mktemp("v") / "clip.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=6", "-f", "lavfi", "-i",
                    "sine=d=6", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(f)], check=True)
    return f


def seg(i, a, b, zh="你好", vi="Xin chào"):
    return {"id": i, "start": a, "end": b, "zh": zh, "vi": vi, "src": "ocr"}


def region(**k):
    return {"id": 1, "kind": "logo", "label": "", "x": .1, "y": .1, "w": .2, "h": .1, "mode": "blur", "enabled": True,
            "span": "ranges" if k.get("ranges") else "all", "ranges": None, "fit": None, **k}
