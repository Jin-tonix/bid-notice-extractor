# 분석 진행 상황을 한 줄씩(NDJSON) 흘려보내는 도우미: 서버가 실제로 끝낸 단계와 실제로 센 값만 보낸다
import json
import logging
import queue
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)
ACCESS_ERRORS = ("disabled", "access_code_required", "rate_limited")
_STOP = object()


def status_of(out: dict) -> int:
    """응답 본문으로 HTTP 상태를 정한다(스트리밍 여부와 상관없이 같은 규칙)."""
    return 200 if out.get("ok") else (403 if out.get("error") in ACCESS_ERRORS else 422)


class Emitter:
    """분석 스레드가 보내는 이벤트를 받아 두고, 쓰기 전용 스레드 하나가 순서대로 소켓에 쓴다.
    소켓이 느리거나 막혀도 분석 스레드는 기다리지 않는다(진행 이벤트가 넘치면 버리고, 단계·결과 이벤트는 지키지만 오래 막지 않는다).
    오래 조용하면 하트비트 줄을 보내 연결이 끊기지 않게 하고, 쓰기가 실패하면(클라이언트가 끊김) 이후 이벤트는 버리고 분석은 계속한다."""

    def __init__(self, write: Callable[[bytes], Any], heartbeat_s: float = 10.0, maxsize: int = 500):
        self._write = write
        self._heartbeat_s = heartbeat_s
        self._q: queue.Queue = queue.Queue(maxsize)
        self.alive = True
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def _put(self, line: bytes, droppable: bool) -> None:
        try:
            if droppable:
                self._q.put_nowait(line)
            else:
                self._q.put(line, timeout=2.0)
        except queue.Full:
            pass  # 쓰기가 심하게 밀려 있으면 이 이벤트는 버린다(분석을 막지 않는다)

    def emit(self, event: dict) -> None:
        if not self.alive:
            return
        line = (json.dumps(event, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        self._put(line, droppable=event.get("event") == "progress")

    def _drain(self) -> None:
        while True:
            try:
                line = self._q.get(timeout=self._heartbeat_s)
            except queue.Empty:
                line = b'{"event": "ping"}\n'
            if line is _STOP:
                return
            if not self.alive:
                continue  # 끊긴 뒤에는 받아서 버린다(분석 스레드가 막히지 않게)
            try:
                self._write(line)
            except Exception:  # noqa: BLE001 - 끊긴 연결 등
                self.alive = False

    def close(self, timeout: float = 30.0) -> None:
        """남은 이벤트를 다 쓰고 쓰기 스레드를 마친다."""
        try:
            self._q.put(_STOP, timeout=2.0)
        except queue.Full:
            self.alive = False
            return
        self._thread.join(timeout)


def stream_analysis(run: Callable[..., dict], payload: dict, client: str, write: Callable[[bytes], Any],
                    heartbeat_s: float = 10.0) -> None:
    """run(payload, client, on_event=...) 를 돌리면서 이벤트를 흘리고, 마지막에 result 이벤트(상태·본문) 하나를 보낸다."""
    em = Emitter(write, heartbeat_s)
    em.emit({"event": "start"})
    try:
        out = run(payload, client, on_event=em.emit)
    except Exception:  # noqa: BLE001 - 내부 오류의 세부 내용은 응답에 담지 않고 서버 로그에만 남긴다
        log.exception("analysis crashed")
        out = {"ok": False, "error": "internal_error", "message": "분석 중 오류가 발생했습니다. 잠시 후 다시 시도하세요.", "issues": []}
    em.emit({"event": "result", "status": status_of(out), "body": out})
    em.close()
