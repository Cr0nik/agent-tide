"""Local, read-only Codex app-server queries over stdio."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from contextlib import contextmanager
from queue import Empty, Queue
from typing import Any, Iterator, TextIO


class CodexRPC:
    def __init__(self, stdin: TextIO, stdout: TextIO) -> None:
        self._stdin = stdin
        self._responses: Queue[dict[str, Any] | None] = Queue()
        self._pending: dict[int, dict[str, Any]] = {}
        self._closed = False

        def read_responses() -> None:
            try:
                for line in stdout:
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(message, dict) and type(message.get("id")) is int:
                        self._responses.put(message)
            finally:
                self._responses.put(None)

        self.reader = threading.Thread(target=read_responses, daemon=True)
        self.reader.start()

    def send(self, method: str, params: dict[str, Any] | None = None, *, id: int | None = None) -> None:
        message: dict[str, Any] = {"method": method}
        if params is not None:
            message["params"] = params
        if id is not None:
            message["id"] = id
        self._stdin.write(json.dumps(message) + "\n")
        self._stdin.flush()

    def receive(self, id: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while id not in self._pending and not self._closed:
            try:
                message = self._responses.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                break
            if message is None:
                self._closed = True
            else:
                self._pending[message["id"]] = message
        return self._pending.pop(id, {})


@contextmanager
def codex_rpc(executable: str, env: dict[str, str]) -> Iterator[CodexRPC]:
    with subprocess.Popen(
        [executable, "-s", "read-only", "-a", "never", "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**env, "NO_COLOR": "1", "TERM": "dumb"},
        shell=False,
    ) as proc:
        assert proc.stdin is not None and proc.stdout is not None
        rpc = CodexRPC(proc.stdin, proc.stdout)
        try:
            rpc.send("initialize", {"clientInfo": {"name": "agent-tide", "version": "1"}}, id=1)
            if "result" not in rpc.receive(1, 10):
                raise TimeoutError("Falha na inicialização do codex app-server")
            rpc.send("initialized")
            yield rpc
        finally:
            proc.kill()
            proc.wait()
            rpc.reader.join(timeout=1)
