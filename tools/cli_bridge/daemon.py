#!/usr/bin/env python3
"""
Bridge daemon: connect a Hardware Buddy device over BLE and expose a loopback
HTTP endpoint that PreToolUse hooks call to ask the device for approval.

Usage:
  pythonw.exe daemon.py            # production (background)
  python daemon.py                 # foreground (logs go to file regardless)
  python daemon.py --mock-ble      # no BLE, type 'once'/'deny' on stdin
"""
import argparse, asyncio, ctypes, json, logging, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

HTTP_PORT = 8765
HEARTBEAT_SEC = 5
PING_SEC = 20            # send {"cmd":"status"} so buddy ack feeds the watchdog
WATCHDOG_SEC = 45        # > PING_SEC + slack, only trips when link truly dead
APPROVE_TIMEOUT_DEFAULT = 25
DEBOUNCE_SEC = 3         # delay before pushing prompt to buddy; coalesces bursts
LINE_MAX = 1023

log: logging.Logger = None  # set in main()

state = {
    "ble_connected": False,
    "client": None,
    "pending": {},          # {id: asyncio.Future}
    "active_prompt": None,  # current {id, tool, hint} on screen
    "rx_buf": b"",
    "last_tx_ms": 0,
    "loop": None,           # asyncio loop
    "lock": None,           # asyncio.Lock — serialize prompts
    "seq": 0,
    "debounce_task": None,  # asyncio.Task for delay-before-push
}


# --- platform helpers -------------------------------------------------------

def ensure_dirs() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "claude-buddy-bridge"
    base.mkdir(parents=True, exist_ok=True)
    return base


def setup_logging(base: Path) -> logging.Logger:
    fh = RotatingFileHandler(base / "daemon.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("buddy")
    logger.setLevel(logging.INFO)
    logger.addHandler(fh)
    # also echo to stderr so foreground runs are debuggable; pythonw discards stderr
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(sh)
    return logger


def pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return bool(ok and code.value == STILL_ACTIVE)


def write_pid(base: Path) -> Path:
    pid_file = base / "daemon.pid"
    if pid_file.exists():
        try:
            old = int(pid_file.read_text().strip())
            if pid_alive(old):
                sys.exit(f"daemon already running (pid {old}). Run bridge_off.bat first.")
        except (ValueError, OSError):
            pass
    tmp = base / "daemon.pid.tmp"
    tmp.write_text(str(os.getpid()))
    tmp.replace(pid_file)
    return pid_file


def now_ms() -> int:
    return int(time.monotonic() * 1000)


# --- BLE I/O ----------------------------------------------------------------

async def send_line(obj: dict) -> None:
    client = state["client"]
    if not client or not client.is_connected:
        return
    line = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
    if len(line) > LINE_MAX:
        log.warning(f"line too long ({len(line)}b), dropping: {obj.get('cmd') or list(obj)[:3]}")
        return
    try:
        await client.write_gatt_char(NUS_RX, line, response=False)
    except Exception as e:
        log.warning(f"write failed: {e}")


async def heartbeat() -> None:
    p = state["active_prompt"]
    snap = {
        "total": 1 if p else 0,
        "running": 0,
        "waiting": 1 if p else 0,
        "msg": "approval pending" if p else "CLI bridge idle",
    }
    if p:
        snap["prompt"] = {"id": p["id"], "tool": p["tool"], "hint": p["hint"]}
    await send_line(snap)


def on_notify(_handle, data: bytes) -> None:
    state["last_tx_ms"] = now_ms()
    state["rx_buf"] += bytes(data)
    while b"\n" in state["rx_buf"]:
        line, state["rx_buf"] = state["rx_buf"].split(b"\n", 1)
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line.decode("utf-8", errors="replace"))
        except Exception:
            log.warning(f"bad json from device: {line[:80]!r}")
            continue
        _handle_rx_obj(obj)


def _handle_rx_obj(obj: dict) -> None:
    cmd = obj.get("cmd")
    if cmd == "permission":
        rid = obj.get("id")
        decision = obj.get("decision")
        fut = state["pending"].get(rid)
        if fut and not fut.done():
            state["loop"].call_soon_threadsafe(fut.set_result, decision)
            log.info(f"buddy decision {rid} -> {decision}")
        else:
            log.info(f"buddy sent unknown id {rid!r}, ignoring")
    elif cmd:
        # ack any other command so the device doesn't get stuck waiting
        asyncio.run_coroutine_threadsafe(
            send_line({"ack": cmd, "ok": True, "n": 0}),
            state["loop"],
        )


def on_disconnect(_client) -> None:
    log.info("ble disconnect callback")
    state["ble_connected"] = False
    if state["loop"]:
        state["loop"].call_soon_threadsafe(_drain_pending_sync, "ble disconnected")


def _drain_pending_sync(reason: str) -> None:
    state["active_prompt"] = None
    for rid, fut in list(state["pending"].items()):
        if not fut.done():
            fut.set_exception(ConnectionError(reason))
    state["pending"].clear()


async def _send_handshake() -> None:
    epoch = int(time.time())
    tz = -time.timezone if not time.daylight else -time.altzone
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "User"
    await send_line({"time": [epoch, tz]})
    await send_line({"cmd": "owner", "name": user[:24]})


async def _ping_loop(client) -> None:
    """Poke buddy every PING_SEC so its ack feeds last_tx_ms; otherwise idle
    devices send no TX and the watchdog would trip on every cycle."""
    while client.is_connected:
        await asyncio.sleep(PING_SEC)
        try:
            await send_line({"cmd": "status"})
        except Exception as e:
            log.warning(f"ping send failed: {e}")
            return


async def ble_loop(mock: bool) -> None:
    if mock:
        await _mock_loop()
        return
    from bleak import BleakClient, BleakScanner

    backoff = 1
    while True:
        try:
            log.info("scanning for Claude-* device (15s)...")
            device = await BleakScanner.find_device_by_filter(
                lambda d, ad: bool(d.name) and d.name.startswith("Claude"),
                timeout=15.0,
            )
            if device is None:
                log.warning(f"no Claude-* device, retry in {backoff}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            log.info(f"connecting to {device.name} [{device.address}]")
            async with BleakClient(device, disconnected_callback=on_disconnect) as client:
                state["client"] = client
                state["ble_connected"] = True
                state["last_tx_ms"] = now_ms()
                await client.start_notify(NUS_TX, on_notify)
                log.info("connected, sending handshake")
                await _send_handshake()
                backoff = 1
                ping_task = asyncio.create_task(_ping_loop(client))
                try:
                    while client.is_connected:
                        await heartbeat()
                        await asyncio.sleep(HEARTBEAT_SEC)
                        if now_ms() - state["last_tx_ms"] > WATCHDOG_SEC * 1000:
                            log.warning(f"watchdog: no TX for {WATCHDOG_SEC}s, forcing disconnect")
                            try:
                                await client.disconnect()
                            except Exception:
                                pass
                            break
                finally:
                    ping_task.cancel()
                    try:
                        await ping_task
                    except (asyncio.CancelledError, Exception):
                        pass
            log.info("loop exit, will reconnect")
        except Exception as e:
            log.exception(f"ble_loop error: {e}")
            _drain_pending_sync(f"ble error: {e}")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
        finally:
            state["client"] = None
            state["ble_connected"] = False


async def _mock_loop() -> None:
    log.info("MOCK MODE — type 'once' or 'deny' on stdin to resolve next pending prompt")
    state["ble_connected"] = True
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            await asyncio.sleep(0.5)
            continue
        line = line.strip().lower()
        if line not in ("once", "deny"):
            log.info(f"mock: unknown input {line!r} (want once/deny)")
            continue
        for rid, fut in list(state["pending"].items()):
            if not fut.done():
                fut.set_result(line)
                log.info(f"mock: resolved {rid} -> {line}")
                break
        else:
            log.info("mock: no pending prompt")


# --- approve coroutine ------------------------------------------------------

async def approve(tool: str, hint: str, timeout: float) -> dict:
    if not state["ble_connected"]:
        return {"decision": "unavailable"}

    # Cancel previous debounce and drain any old prompt so earlier HTTP handlers
    # return unavailable (their hooks fall back to native CLI prompt).
    old_task = state["debounce_task"]
    if old_task and not old_task.done():
        old_task.cancel()
    _drain_pending_sync("superseded by newer prompt")

    state["seq"] += 1
    rid = f"req_{state['seq']}"
    fut = state["loop"].create_future()
    state["pending"][rid] = fut
    state["active_prompt"] = {"id": rid, "tool": tool, "hint": hint}
    log.info(f"prompt {rid}: {tool} {hint!r} (debounce {DEBOUNCE_SEC}s)")

    async def _push_after_delay():
        try:
            await asyncio.sleep(DEBOUNCE_SEC)
            if state["active_prompt"] and state["active_prompt"]["id"] == rid:
                await heartbeat()
        except asyncio.CancelledError:
            pass

    state["debounce_task"] = asyncio.create_task(_push_after_delay())

    try:
        decision = await asyncio.wait_for(fut, timeout=timeout)
    except asyncio.TimeoutError:
        decision = "timeout"
        log.info(f"prompt {rid} timed out")
    except ConnectionError:
        decision = "unavailable"
        log.info(f"prompt {rid} aborted (superseded or ble lost)")
    finally:
        state["pending"].pop(rid, None)
        state["active_prompt"] = None
        if state["debounce_task"] and not state["debounce_task"].done():
            state["debounce_task"].cancel()
        state["debounce_task"] = None
        try:
            await heartbeat()  # clear prompt from device screen
        except Exception:
            pass
    return {"decision": decision}


# --- HTTP -------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/approve":
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            self.send_error(400)
            return
        tool = str(req.get("tool", "?"))[:32]
        hint = str(req.get("hint", ""))[:64]
        timeout = max(1.0, min(float(req.get("timeout", APPROVE_TIMEOUT_DEFAULT)), 60.0))

        coro = approve(tool, hint, timeout)
        fut = asyncio.run_coroutine_threadsafe(coro, state["loop"])
        try:
            result = fut.result(timeout=timeout + DEBOUNCE_SEC + 5)
        except Exception as e:
            log.exception(f"http handler: {e}")
            result = {"decision": "error", "err": str(e)}

        body = json.dumps(result).encode("utf-8")
        status = 200 if result.get("decision") in ("once", "deny") else 503
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        log.info("http " + (fmt % args))


def start_http() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True, name="http")
    t.start()
    log.info(f"http listening on 127.0.0.1:{HTTP_PORT}")


# --- main -------------------------------------------------------------------

async def main_async(mock: bool) -> None:
    state["loop"] = asyncio.get_running_loop()
    start_http()
    try:
        await ble_loop(mock)
    finally:
        _drain_pending_sync("shutting down")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock-ble", action="store_true", help="don't connect BLE; resolve prompts from stdin")
    args = ap.parse_args()

    base = ensure_dirs()
    global log
    log = setup_logging(base)
    pid_file = write_pid(base)
    log.info(f"daemon starting pid={os.getpid()} mock={args.mock_ble}")

    try:
        asyncio.run(main_async(args.mock_ble))
    except KeyboardInterrupt:
        log.info("interrupted")
    finally:
        try:
            pid_file.unlink()
        except OSError:
            pass
        log.info("daemon stopped")


if __name__ == "__main__":
    main()
