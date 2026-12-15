"""本地四进程启动器：Portal + coc/dnd/custom 三个模式服务。

用法：
    python scripts/dev_up.py              # 真实模型（读 .env）
    python scripts/dev_up.py --mock       # Mock 模型，不耗余额
    python scripts/dev_up.py --stop       # 停止由本脚本启动的进程

Portal 默认 8900；三个模式服务用系统分配的临时端口，只在本机内部使用。
日志：data/runtime/*.log
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402

RUNTIME = ROOT / "data" / "runtime"
PID_FILE = RUNTIME / "pids.json"
MODES = ("coc", "dnd", "custom")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="本地四进程启动器")
    parser.add_argument("--portal-port", type=int, default=8900)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--stop", action="store_true")
    return parser.parse_args()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_health(url: str, proc: subprocess.Popen, timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"进程提前退出：{url}")
        try:
            response = httpx.get(f"{url}/health", timeout=1)
            if response.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"健康检查超时：{url}")


def _database_url(
    base: str,
    mode: str,
    *,
    prefix: str | None = None,
    charset: str | None = None,
) -> str:
    """把 MySQL 基础连接串派生为 <prefix><mode> 库连接串。"""
    parts = urlsplit(base)
    query = dict(parse_qsl(parts.query))
    query.setdefault("charset", charset or settings.trpg_mysql_charset)
    database = f"{prefix or settings.trpg_mysql_db_prefix}{mode}"
    return urlunsplit(
        (parts.scheme, parts.netloc, f"/{database}", urlencode(query), parts.fragment)
    )


def _base_env(mock: bool) -> dict[str, str]:
    env = os.environ.copy()
    env["ANALYTICS_ENABLED"] = "true"
    env["AGENT_WORKER_ENABLED"] = "true"
    if mock:
        env["LLM_PROVIDER"] = "mock"
    return env


def start(portal_port: int, mock: bool) -> None:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if PID_FILE.exists():
        print("检测到已有 pids.json；先执行 python scripts/dev_up.py --stop")
        return
    base_env = _base_env(mock)
    mysql_base = (settings.trpg_mysql_base or "").strip()
    pids: dict[str, int] = {}
    service_urls: dict[str, str] = {}
    try:
        for mode in MODES:
            env = base_env.copy()
            env["APP_MODE"] = mode
            if mysql_base:
                env["MODE_DATABASE_URL"] = _database_url(mysql_base, mode)
            else:
                env["MODE_DATABASE_URL"] = (
                    f"sqlite:///{ROOT / 'data' / f'trpg_{mode}.db'}"
                )
            env.pop("DATABASE_URL", None)
            port = _free_port()
            log_path = RUNTIME / f"{mode}.log"
            with log_path.open("w") as log:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        str(ROOT / "scripts" / "run_house.py"),
                        "--mode",
                        mode,
                        "--port",
                        str(port),
                    ],
                    cwd=ROOT,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            pids[mode] = proc.pid
            service_urls[mode] = f"http://127.0.0.1:{port}"
            _wait_health(service_urls[mode], proc)
            print(f"[dev_up] {mode} -> {service_urls[mode]} (pid {proc.pid})")

        portal_env = base_env.copy()
        portal_env["DATABASE_URL"] = (
            _database_url(mysql_base, "portal")
            if mysql_base
            else f"sqlite:///{ROOT / 'data' / 'portal.db'}"
        )
        portal_env.pop("APP_MODE", None)
        portal_env.pop("MODE_DATABASE_URL", None)
        portal_env["COC_SERVICE_URL"] = service_urls["coc"]
        portal_env["DND_SERVICE_URL"] = service_urls["dnd"]
        portal_env["CUSTOM_SERVICE_URL"] = service_urls["custom"]
        portal_log = RUNTIME / "portal.log"
        with portal_log.open("w") as log:
            portal = subprocess.Popen(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "run_portal.py"),
                    "--port",
                    str(portal_port),
                ],
                cwd=ROOT,
                env=portal_env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        pids["portal"] = portal.pid
        _wait_health(f"http://127.0.0.1:{portal_port}", portal)
        PID_FILE.write_text(
            json.dumps(
                {
                    "pids": pids,
                    "service_urls": service_urls,
                    "portal_url": f"http://127.0.0.1:{portal_port}",
                    "mock": mock,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        print(f"\n[dev_up] 打开：http://127.0.0.1:{portal_port}")
        print(f"[dev_up] 日志：{RUNTIME}")
        print("[dev_up] 停止：python scripts/dev_up.py --stop")
        # 层治理自检：每次启动都提示简图与模块归属是否同步。
        try:
            from app.application.platform_layers import validate_registry

            issues = validate_registry(ROOT)
            print(
                "[dev_up] 层自检："
                + ("PASS" if not issues else f"FAIL（{len(issues)} 个问题）")
            )
            if issues:
                print("[dev_up] 修复：python scripts/layers.py check")
        except Exception as exc:  # 自检失败不应阻止本地启动
            print(f"[dev_up] 层自检跳过：{exc}")
    except Exception:
        for pid in pids.values():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        raise


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    stat_path = Path(f"/proc/{int(pid)}/stat")
    try:
        # 僵尸进程（Z）已退出，不应视为仍在运行。
        state = stat_path.read_text().split(")", 1)[1].split()[0]
        return state != "Z"
    except (OSError, IndexError):
        return True


def stop() -> None:
    if not PID_FILE.exists():
        print("没有找到 pids.json；可能不是本脚本启动的。")
        return
    data = json.loads(PID_FILE.read_text())
    pids = {name: int(pid) for name, pid in (data.get("pids") or {}).items()}
    for name, pid in pids.items():
        if not _pid_alive(pid):
            print(f"[dev_up] {name} 已不在运行 (pid {pid})")
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"[dev_up] stopping {name} (pid {pid})")
        except OSError:
            print(f"[dev_up] {name} 已不在运行 (pid {pid})")
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if not any(_pid_alive(pid) for pid in pids.values()):
            break
        time.sleep(0.1)
    for name, pid in pids.items():
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
                print(f"[dev_up] force stopped {name} (pid {pid})")
            except OSError:
                pass
    deadline = time.time() + 2.0
    while time.time() < deadline and any(_pid_alive(pid) for pid in pids.values()):
        time.sleep(0.05)
    for name, pid in pids.items():
        status = "running" if _pid_alive(pid) else "stopped"
        print(f"[dev_up] {name} {status} (pid {pid})")
    PID_FILE.unlink(missing_ok=True)


def main() -> None:
    args = parse_args()
    if args.stop:
        stop()
        return
    start(args.portal_port, args.mock)


if __name__ == "__main__":
    main()
