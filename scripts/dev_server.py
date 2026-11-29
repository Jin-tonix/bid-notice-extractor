# 로컬 개발용: web/ 정적 파일과 /api/analyze 를 한 포트에서 띄운다(Vercel 의 구성을 흉내 낸다).
#   ANALYZE_ENABLED=1 .venv/bin/python -m scripts.dev_server 8000
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(".env")
from api.analyze import handler as api_handler  # noqa: E402

WEB = Path(__file__).resolve().parent.parent / "web"


class Dev(SimpleHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        if self.path.split("?")[0] == "/api/analyze":
            return api_handler.do_POST(self)  # type: ignore[arg-type]
        self.send_error(404)

    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] == "/api/analyze":
            return api_handler.do_GET(self)  # type: ignore[arg-type]
        return super().do_GET()

    _send = api_handler._send


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    ThreadingHTTPServer(("127.0.0.1", port), partial(Dev, directory=str(WEB))).serve_forever()
