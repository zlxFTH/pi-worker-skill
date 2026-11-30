#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# ///
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

WORKERS_DIR = ".pi-workers"

def sock_path(cwd: str, name: str) -> str:
  tag = hashlib.sha1(cwd.encode()).hexdigest()[:8]
  return f"/tmp/pi-ctl-{tag}-{name}.sock"

def worker_dir(cwd: str, name: str) -> Path:
  return Path(cwd) / WORKERS_DIR / name

def compact_args(args: dict) -> str:
  if not isinstance(args, dict):
    return ""
  for key in ("command", "path", "pattern", "query", "url"):
    if key in args and isinstance(args[key], str):
      val = args[key].replace("\n", " ").strip()
      return val[:60] + ("..." if len(val) > 60 else "")
  return ""

def extract_text(msg: dict) -> str:
  content = msg.get("content")
  if isinstance(content, str):
    return content.strip()
  if isinstance(content, list):
    parts = [
      b.get("text", "")
      for b in content
      if isinstance(b, dict) and b.get("type") == "text"
    ]
    return "\n".join(p for p in parts if p).strip()
  return ""

class Daemon:
  def __init__(self, cwd: str, name: str, pi_args: list[str]) -> None:
    self.cwd = cwd
    self.name = name
    self.wdir = worker_dir(cwd, name)
    self.wdir.mkdir(parents=True, exist_ok=True)
    self.sock = sock_path(cwd, name)
    self.log_path = self.wdir / "events.log"
    self.err_file = open(self.wdir / "daemon.err", "ab")
    session = str(self.wdir / "session.jsonl")
    cmd = ["pi", "--mode", "rpc", "--session", session, *pi_args]
    self.proc = subprocess.Popen(
      cmd,
      cwd=cwd,
      stdin=subprocess.PIPE,
      stdout=subprocess.PIPE,
      stderr=self.err_file,
    )
    self.cond = threading.Condition()
    self.write_lock = threading.Lock()
    self.pending: dict[str, dict] = {}
    self.req_seq = 0
    self.run_seq = 0
    self.status = "idle"
    self.started_at: float | None = None
    self.current_tool: str | None = None
    self.events: list[str] = []
    self.last_text = ""
    self.stopping = False
    self.srv: socketserver.ThreadingUnixStreamServer | None = None

  def log(self, line: str) -> None:
    ts = time.strftime("%H:%M:%S")
    entry = f"{ts} {line}"
    with self.cond:
      self.events.append(entry)
      self.cond.notify_all()
    with open(self.log_path, "a", encoding="utf-8") as f:
      f.write(entry + "\n")

  def send_rpc(self, payload: dict, timeout: float = 15.0) -> dict:
    with self.cond:
      self.req_seq += 1
      rid = f"r-{self.req_seq}"
      ev = threading.Event()
      slot: dict = {"event": ev, "resp": None}
      self.pending[rid] = slot
    msg = dict(payload, id=rid)
    raw = (json.dumps(msg) + "\n").encode("utf-8")
    with self.write_lock:
      assert self.proc.stdin is not None
      self.proc.stdin.write(raw)
      self.proc.stdin.flush()
    if not ev.wait(timeout):
      with self.cond:
        self.pending.pop(rid, None)
      return {"success": False, "error": "rpc timeout"}
    return slot["resp"]

  def read_loop(self) -> None:
    assert self.proc.stdout is not None
    while True:
      raw = self.proc.stdout.readline()
      if not raw:
        break
      line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
      if not line:
        continue
      try:
        rec = json.loads(line)
      except json.JSONDecodeError:
        continue
      self._handle_record(rec)
    with self.cond:
      self.status = "exited"
      self.current_tool = None
      self.run_seq += 1
      self.cond.notify_all()

  def _handle_record(self, rec: dict) -> None:
    rtype = rec.get("type")
    if rtype == "response":
      rid = rec.get("id")
      with self.cond:
        slot = self.pending.pop(rid, None)
      if slot is not None:
        slot["resp"] = rec
        slot["event"].set()
      return
    if rtype == "message_update":
      return
    if rtype == "agent_start":
      with self.cond:
        self.status = "running"
        self.started_at = time.time()
      self.log("[run] started")
    elif rtype == "turn_start":
      self.log("[turn] started")
    elif rtype == "tool_execution_start":
      tname = rec.get("toolName", "tool")
      summary = compact_args(rec.get("args", {}))
      with self.cond:
        self.current_tool = tname
      self.log(f"[tool+] {tname} {summary}".strip())
    elif rtype == "tool_execution_end":
      tname = rec.get("toolName", "tool")
      ok = "err" if rec.get("isError") else "ok"
      ms = rec.get("durationMs")
      dur = f" ({ms}ms)" if ms is not None else ""
      with self.cond:
        self.current_tool = None
      self.log(f"[tool-] {tname} {ok}{dur}")
    elif rtype == "message_end":
      msg = rec.get("message", {})
      if msg.get("role") == "assistant":
        text = extract_text(msg)
        if text:
          with self.cond:
            self.last_text = text
    elif rtype == "agent_settled":
      aborted = bool(rec.get("aborted"))
      with self.cond:
        self.status = "aborted" if aborted else "idle"
        self.current_tool = None
        self.run_seq += 1
        self.cond.notify_all()
      self.log("[run] aborted" if aborted else "[run] settled")

  def shutdown(self) -> None:
    self.stopping = True
    try:
      if self.proc.stdin:
        self.proc.stdin.close()
    except OSError:
      pass
    try:
      self.proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
      self.proc.terminate()
      try:
        self.proc.wait(timeout=2.0)
      except subprocess.TimeoutExpired:
        self.proc.kill()
    self.err_file.close()
    if os.path.exists(self.sock):
      os.unlink(self.sock)
    shutil.rmtree(self.wdir, ignore_errors=True)
    parent = Path(self.cwd) / WORKERS_DIR
    if parent.exists() and not any(parent.iterdir()):
      parent.rmdir()
    if self.srv:
      threading.Thread(target=self.srv.shutdown, daemon=True).start()

def stream_wait(daemon: Daemon, wfile, target_seq: int, idx: int) -> None:
  while True:
    with daemon.cond:
      while idx < len(daemon.events):
        line = daemon.events[idx]
        idx += 1
        wfile.write((json.dumps({"event": line}) + "\n").encode("utf-8"))
        wfile.flush()
      if daemon.run_seq > target_seq or daemon.status == "exited":
        done = {
          "done": True,
          "status": daemon.status,
          "text": daemon.last_text,
        }
        wfile.write((json.dumps(done) + "\n").encode("utf-8"))
        wfile.flush()
        return
      daemon.cond.wait(timeout=1.0)

def make_handler(daemon: Daemon):
  class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
      raw = self.rfile.readline()
      if not raw:
        return
      req = json.loads(raw.decode("utf-8"))
      cmd = req.get("cmd")
      if cmd == "prompt":
        with daemon.cond:
          seq = daemon.run_seq
          idx = len(daemon.events)
        resp = daemon.send_rpc({"type": "prompt", "message": req["message"]})
        if not resp.get("success"):
          self._send({"ok": False, "error": resp.get("error", "failed")})
          return
        disp = resp.get("data", {}).get("disposition", "started")
        if req.get("bg") or disp == "handled":
          self._send({"ok": True, "disposition": disp})
          return
        self._send({"ok": True, "disposition": disp, "streaming": True})
        stream_wait(daemon, self.wfile, seq, idx)
      elif cmd == "steer":
        resp = daemon.send_rpc({"type": "steer", "message": req["message"]})
        if resp.get("success"):
          daemon.log(f"[steer] {req['message']}")
          self._send({"ok": True})
        else:
          self._send({"ok": False, "error": resp.get("error", "failed")})
      elif cmd == "abort":
        daemon.send_rpc({"type": "clear_queue"})
        resp = daemon.send_rpc({"type": "abort"})
        self._send({"ok": bool(resp.get("success"))})
      elif cmd == "status":
        n = int(req.get("n", 20))
        with daemon.cond:
          elapsed = None
          if daemon.status == "running" and daemon.started_at:
            elapsed = round(time.time() - daemon.started_at, 1)
          data = {
            "ok": True,
            "worker": daemon.name,
            "status": daemon.status,
            "elapsed": elapsed,
            "tool": daemon.current_tool,
            "events": daemon.events[-n:] if n > 0 else [],
            "text": daemon.last_text,
          }
        self._send(data)
      elif cmd == "wait":
        with daemon.cond:
          running = daemon.status == "running"
          seq = daemon.run_seq
          idx = len(daemon.events)
          st = daemon.status
          txt = daemon.last_text
        if not running:
          self._send({"done": True, "status": st, "text": txt})
          return
        stream_wait(daemon, self.wfile, seq, idx)
      elif cmd == "stop":
        self._send({"ok": True})
        threading.Thread(target=daemon.shutdown, daemon=True).start()

    def _send(self, obj: dict) -> None:
      self.wfile.write((json.dumps(obj) + "\n").encode("utf-8"))
      self.wfile.flush()

  return Handler

def run_daemon(cwd: str, name: str, pi_args: list[str]) -> int:
  sp = sock_path(cwd, name)
  if os.path.exists(sp):
    os.unlink(sp)
  daemon = Daemon(cwd, name, pi_args)
  reader = threading.Thread(target=daemon.read_loop, daemon=True)
  reader.start()

  class Server(socketserver.ThreadingUnixStreamServer):
    allow_reuse_address = True

  srv = Server(sp, make_handler(daemon))
  daemon.srv = srv
  try:
    srv.serve_forever()
  finally:
    if not daemon.stopping:
      daemon.shutdown()
  return 0

def call_sock(sp: str, req: dict) -> list[dict]:
  with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
    s.connect(sp)
    s.sendall((json.dumps(req) + "\n").encode("utf-8"))
    f = s.makefile("r", encoding="utf-8")
    return [json.loads(line) for line in f if line.strip()]

def stream_sock(sp: str, req: dict) -> int:
  with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
    s.connect(sp)
    s.sendall((json.dumps(req) + "\n").encode("utf-8"))
    f = s.makefile("r", encoding="utf-8")
    for line in f:
      if not line.strip():
        continue
      msg = json.loads(line)
      if msg.get("ok") is False:
        print(f"error: {msg.get('error')}", file=sys.stderr)
        return 1
      if "event" in msg:
        print(msg["event"], flush=True)
      elif msg.get("done"):
        if msg.get("text"):
          print(msg["text"])
        return 0 if msg.get("status") != "exited" else 1
      elif msg.get("ok") and not msg.get("streaming"):
        print(f"started ({msg.get('disposition')})")
        return 0
  return 0

def ensure_daemon(cwd: str, name: str, pi_args: list[str]) -> str:
  sp = sock_path(cwd, name)
  if os.path.exists(sp):
    try:
      call_sock(sp, {"cmd": "status", "n": 0})
      return sp
    except OSError:
      os.unlink(sp)
  wdir = worker_dir(cwd, name)
  wdir.mkdir(parents=True, exist_ok=True)
  cmd = [sys.executable, __file__, "_daemon", "--cwd", cwd, "-w", name]
  if pi_args:
    cmd.extend(["--", *pi_args])
  subprocess.Popen(
    cmd,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    start_new_session=True,
  )
  for _ in range(50):
    if os.path.exists(sp):
      try:
        call_sock(sp, {"cmd": "status", "n": 0})
        return sp
      except OSError:
        pass
    time.sleep(0.1)
  raise RuntimeError(f"failed to start worker '{name}'")

def cmd_ls(cwd: str) -> int:
  root = Path(cwd) / WORKERS_DIR
  if not root.exists():
    print("no workers")
    return 0
  dirs = sorted(p.name for p in root.iterdir() if p.is_dir())
  if not dirs:
    print("no workers")
    return 0
  for name in dirs:
    sp = sock_path(cwd, name)
    try:
      res = call_sock(sp, {"cmd": "status", "n": 0})[0]
      st = res["status"]
      extra = f" tool={res['tool']}" if res.get("tool") else ""
      if res.get("elapsed") is not None:
        extra += f" {res['elapsed']}s"
      print(f"{name}\t{st}{extra}")
    except OSError:
      print(f"{name}\tdead")
  return 0

def stop_one(cwd: str, name: str) -> None:
  sp = sock_path(cwd, name)
  if os.path.exists(sp):
    try:
      call_sock(sp, {"cmd": "stop"})
      for _ in range(30):
        if not os.path.exists(sp):
          return
        time.sleep(0.1)
    except OSError:
      if os.path.exists(sp):
        os.unlink(sp)
  shutil.rmtree(worker_dir(cwd, name), ignore_errors=True)
  parent = Path(cwd) / WORKERS_DIR
  if parent.exists() and not any(parent.iterdir()):
    parent.rmdir()

def main() -> int:
  p = argparse.ArgumentParser(prog="pi_ctl.py")
  sub = p.add_subparsers(dest="cmd", required=True)

  p_run = sub.add_parser("run")
  p_run.add_argument("-w", "--worker", default="default")
  p_run.add_argument("--bg", action="store_true")
  p_run.add_argument("prompt")
  p_run.add_argument("pi_args", nargs=argparse.REMAINDER)

  p_st = sub.add_parser("status")
  p_st.add_argument("-w", "--worker", default="default")
  p_st.add_argument("-n", type=int, default=20)

  p_steer = sub.add_parser("steer")
  p_steer.add_argument("-w", "--worker", default="default")
  p_steer.add_argument("message")

  p_ab = sub.add_parser("abort")
  p_ab.add_argument("-w", "--worker", default="default")

  p_wait = sub.add_parser("wait")
  p_wait.add_argument("-w", "--worker", default="default")

  sub.add_parser("ls")

  p_stop = sub.add_parser("stop")
  p_stop.add_argument("-w", "--worker", default="default")
  p_stop.add_argument("--all", action="store_true")

  p_dm = sub.add_parser("_daemon")
  p_dm.add_argument("--cwd", required=True)
  p_dm.add_argument("-w", "--worker", required=True)
  p_dm.add_argument("pi_args", nargs=argparse.REMAINDER)

  args = p.parse_args()
  cwd = os.getcwd()

  if args.cmd == "_daemon":
    extra = [a for a in args.pi_args if a != "--"]
    return run_daemon(args.cwd, args.worker, extra)
  if args.cmd == "ls":
    return cmd_ls(cwd)
  if args.cmd == "stop":
    if args.all:
      root = Path(cwd) / WORKERS_DIR
      if root.exists():
        for d in list(root.iterdir()):
          if d.is_dir():
            stop_one(cwd, d.name)
    else:
      stop_one(cwd, args.worker)
    return 0
  if args.cmd == "run":
    extra = [a for a in args.pi_args if a != "--"]
    sp = ensure_daemon(cwd, args.worker, extra)
    return stream_sock(
      sp, {"cmd": "prompt", "message": args.prompt, "bg": args.bg}
    )

  sp = sock_path(cwd, args.worker)
  if args.cmd == "status":
    res = call_sock(sp, {"cmd": "status", "n": args.n})[0]
    head = f"[{res['worker']}] {res['status']}"
    if res.get("elapsed") is not None:
      head += f" ({res['elapsed']}s)"
    if res.get("tool"):
      head += f" tool={res['tool']}"
    print(head)
    for ev in res.get("events", []):
      print(ev)
    if res["status"] != "running" and res.get("text"):
      print("---\n" + res["text"])
    return 0
  if args.cmd == "steer":
    res = call_sock(sp, {"cmd": "steer", "message": args.message})[0]
    if not res.get("ok"):
      print(f"error: {res.get('error')}", file=sys.stderr)
      return 1
    print("steered")
    return 0
  if args.cmd == "abort":
    res = call_sock(sp, {"cmd": "abort"})[0]
    print("aborted" if res.get("ok") else "abort failed")
    return 0 if res.get("ok") else 1
  if args.cmd == "wait":
    return stream_sock(sp, {"cmd": "wait"})
  return 1

if __name__ == "__main__":
  raise SystemExit(main())
