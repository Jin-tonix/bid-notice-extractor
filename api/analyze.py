# Vercel Python 함수: POST /api/analyze {"url": "...", "code": "(선택)"} -> 분석 결과 JSON
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BIDLENS_DATA_DIR", "/tmp/bidlens")  # 서버리스는 /tmp 만 쓸 수 있다
os.environ.setdefault("BIDLENS_STRICT_NET", "1")  # 내부망 주소로 향하는 요청 차단
os.environ.setdefault("OCR_ENABLED", "0")  # 서버리스에서는 PaddleOCR 를 쓰지 않는다(로컬 앱에서만)
os.environ.setdefault("LLM_TIMEOUT", "20")  # LLM 한 번의 외부 호출 대기 상한(함수 전체 제한은 vercel.json 참조)
os.environ.setdefault("DECISION_TIMEOUT", "15")

from src import service, streaming  # noqa: E402

MAX_BODY = 20_000


class handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                raise ValueError("bad length")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"ok": False, "error": "bad_request", "message": "JSON 요청 본문이 필요합니다."})
            return
        client = (self.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if payload.get("stream") is True:  # 진행 상황을 한 줄씩 흘려보낸다. 없으면 예전처럼 한 번에 응답한다
            early = service.precheck(payload, client)  # 접근 코드·요청 제한·주소 오류는 스트림을 열기 전에 정상 HTTP 상태로 응답한다
            if early is not None:
                self._send(streaming.status_of(early), early)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            def write(line: bytes) -> None:
                self.wfile.write(line)
                self.wfile.flush()
            streaming.stream_analysis(service.run, payload, client, write)
            return
        out = service.analyze(payload, client)
        self._send(streaming.status_of(out), out)

    def do_GET(self) -> None:  # noqa: N802
        self._send(200, {"ok": True, "enabled": os.environ.get("ANALYZE_ENABLED") == "1",
                         "needs_code": bool(os.environ.get("DEMO_CODE"))})
