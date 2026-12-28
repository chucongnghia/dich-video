"""LLM giả, chuẩn OpenAI, để thử phần dịch không cần key. Chạy: python tests/mock_llm.py CỔNG"""
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

state = {"calls": 0, "drop_once": True}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, obj, **hd):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {"Content-Type": "application/json", "Content-Length": str(len(b)), **hd}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer test-key-123456":
            return self.send(401, {"error": {"message": "bad key test-key-xxx"}})
        self.send(200, {"data": [{"id": "models/mock-b"}, {"id": "mock-a"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state["calls"] += 1
        if self.headers.get("Authorization") != "Bearer test-key-123456":
            return self.send(401, {"error": {"message": "bad key"}})
        if state["calls"] == 2:
            return self.send(429, {"error": {"message": "slow down"}}, **{"Retry-After": "0.2"})
        user = body["messages"][1]["content"]
        if "đạo diễn lồng tiếng" in body["messages"][0]["content"]:
            n = len(user.splitlines())
            out = {"buon": [*range(2, n + 1, 4)], "cang": [*range(3, n + 1, 4)], "vui": [*range(4, n + 1, 4)], "noi": [*range(1, n + 1, 4)]}
        elif "viết tiêu đề cho video ngắn" in body["messages"][0]["content"]:
            out = {"titles": [f"{t} {state['calls']}" for t in ("Ông lão *khó tính nhất* phố", "Vì sao *cả phố* sợ ông?", "Đừng vội ghét *ông lão này* 😢", "Ông muốn đi, *cả phố* không cho", "Một người lạ *đổi cả đời* ông")]}
        elif "Dịch các câu sau:" not in user:
            out = {"summary": "Vlog du lịch, xưng mình và các bạn.", "glossary": {"李明": "Lý Minh"}}
        else:
            items = json.loads(user.split("Dịch các câu sau:\n")[1])
            if state["drop_once"] and len(items) > 2:
                state["drop_once"] = False
                items = items[:-1]  # bỏ sót một câu để thử cơ chế hỏi lại
            out = {"items": [{"id": i["id"], "vi": f"Câu dịch thử số {i['id']}, chữ Việt có dấu: ắ ễ ộ ữ."} for i in items]}
        self.send(200, {"choices": [{"finish_reason": "stop", "message": {
            "content": "```json\n" + json.dumps(out, ensure_ascii=False) + "\n```"}}]})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
