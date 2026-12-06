"""Running Lean on generated files.

Two backends share one interface (:meth:`run`):

* :class:`LeanCLI` writes the file to disk and runs ``lake env lean --json``.
  Every call pays the import cost (a few seconds for Mathlib + the library)
  but needs nothing beyond a built Lean project.
* :class:`LeanREPL` keeps a ``leanprover-community/repl`` process alive with
  the imports loaded once, so each check only elaborates the new declaration.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Message:
    severity: str  # "error" | "warning" | "information"
    line: int
    column: int
    end_line: int
    end_column: int
    text: str

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class RunResult:
    messages: list[Message] = field(default_factory=list)
    returncode: int = 0
    timed_out: bool = False
    seconds: float = 0.0
    stderr: str = ""

    @property
    def errors(self) -> list[Message]:
        return [m for m in self.messages if m.severity == "error"]


def parse_messages(stdout: str) -> list[Message]:
    """Parse the JSON lines printed by ``lean --json``."""
    out = []
    for raw in stdout.splitlines():
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            continue
        pos = d.get("pos") or {"line": 0, "column": 0}
        end = d.get("endPos") or pos
        out.append(
            Message(
                severity=d.get("severity", "information"),
                line=pos.get("line", 0),
                column=pos.get("column", 0),
                end_line=end.get("line", 0),
                end_column=end.get("column", 0),
                text=d.get("data", ""),
            )
        )
    return out


def find_lake() -> str:
    lake = shutil.which("lake")
    if lake:
        return lake
    cand = Path.home() / ".elan" / "bin" / "lake"
    if cand.exists():
        return str(cand)
    raise FileNotFoundError("`lake` not found; install elan (https://github.com/leanprover/elan)")


class LeanCLI:
    """Run Lean files through ``lake env lean --json`` inside the Lean project."""

    def __init__(self, project: str | Path, timeout: float = 300.0, memory_mb: int | None = None):
        self.project = Path(project).resolve()
        self.timeout = timeout
        self.memory_mb = memory_mb
        self.lake = find_lake()

    def run(self, text: str, timeout: float | None = None) -> RunResult:
        tmpdir = self.project / ".lake" / "morsebench-tmp"
        tmpdir.mkdir(parents=True, exist_ok=True)
        fd, path = tempfile.mkstemp(suffix=".lean", dir=tmpdir)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        cmd = [self.lake, "env", "lean", "--json"]
        if self.memory_mb:
            cmd.append(f"--memory={self.memory_mb}")
        cmd.append(path)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.project,
                capture_output=True,
                text=True,
                timeout=timeout or self.timeout,
            )
            res = RunResult(
                parse_messages(proc.stdout), proc.returncode, False, time.monotonic() - t0, proc.stderr
            )
        except subprocess.TimeoutExpired:
            res = RunResult([], -1, True, time.monotonic() - t0, "timeout")
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        return res

    def close(self) -> None:  # interface parity with LeanREPL
        pass


class LeanREPL:
    """A persistent ``repl`` process with the file header already elaborated.

    Commands are sent as JSON; the header environment is reused for every
    check, so elaborating a candidate proof costs only the proof itself.
    The process is restarted after a timeout or crash.
    """

    def __init__(self, project: str | Path, header: str, timeout: float = 300.0):
        self.project = Path(project).resolve()
        self.header = header
        self.timeout = timeout
        self.lake = find_lake()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._env: int | None = None
        self.header_lines = header.count("\n")

    # -- process management -------------------------------------------------
    def _start(self) -> None:
        self._proc = subprocess.Popen(
            [self.lake, "env", str(self.project / ".lake/packages/REPL/.lake/build/bin/repl")],
            cwd=self.project,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        resp = self._send({"cmd": self.header}, self.timeout)
        if resp is None or "env" not in resp:
            raise RuntimeError(f"REPL failed to load header: {resp}")
        self._env = resp["env"]

    def _send(self, payload: dict, timeout: float) -> dict | None:
        assert self._proc and self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(json.dumps(payload) + "\n\n")
        self._proc.stdin.flush()
        result: dict = {}

        def reader() -> None:
            buf = []
            assert self._proc and self._proc.stdout
            for line in self._proc.stdout:
                if not line.strip():
                    if buf:
                        break
                    continue
                buf.append(line)
            try:
                result["v"] = json.loads("".join(buf)) if buf else None
            except json.JSONDecodeError:
                result["v"] = None

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        th.join(timeout)
        if th.is_alive():
            self._kill()
            return {"timeout": True}
        return result.get("v")

    def _kill(self) -> None:
        if self._proc:
            self._proc.kill()
            self._proc.wait()
        self._proc = None
        self._env = None

    def close(self) -> None:
        with self._lock:
            self._kill()

    # -- interface ----------------------------------------------------------
    def run(self, text: str, timeout: float | None = None) -> RunResult:
        """Run a file whose first lines are exactly ``self.header``."""
        if not text.startswith(self.header):
            raise ValueError("file does not start with the REPL header")
        body = text[len(self.header) :]
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            t0 = time.monotonic()
            resp = self._send({"cmd": body, "env": self._env}, timeout or self.timeout)
            dt = time.monotonic() - t0
        if resp is None:
            self.close()
            return RunResult([], -1, False, dt, "repl crashed")
        if resp.get("timeout"):
            return RunResult([], -1, True, dt, "timeout")
        msgs = []
        off = self.header_lines
        for m in resp.get("messages", []):
            pos = m.get("pos") or {"line": 0, "column": 0}
            end = m.get("endPos") or pos
            sev = {"info": "information"}.get(m.get("severity", "information"), m.get("severity"))
            msgs.append(
                Message(
                    sev, pos["line"] + off, pos["column"], end["line"] + off, end["column"], m.get("data", "")
                )
            )
        return RunResult(msgs, 0, False, dt, "")
