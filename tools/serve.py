"""行迹 Windows 托管器。默认仅在本机运行，显式指定 --public 才建立 SSH 转发。"""

import argparse
import ctypes
import http.client
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LOCK = DATA / "serve.lock"
STOP = DATA / "stop.flag"
PUBLISH = DATA / "publish.flag"
STATUS = DATA / "service_status.txt"
URL = DATA / "public_url.txt"
PORT = 8166
LOCAL = f"http://127.0.0.1:{PORT}"
PUBLIC = re.compile(r"https://[a-z0-9]{5,63}\.srv\.us")
HOST_KEY = "srv.us ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIpS9PVjoJ6ZkrOkE7+kwipzwk658AP53s2u2LyZGniR"
WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UVICORN = [
    sys.executable,
    "-m",
    "uvicorn",
    "app.main:app",
    "--host",
    "127.0.0.1",
    "--port",
    str(PORT),
    "--no-proxy-headers",
    "--no-access-log",
    "--limit-concurrency",
    "48",
]


def fetch(base, path, timeout=8, maximum=4 * 1024 * 1024):
    """直接连到目标服务器。http.client 不使用系统代理、不跟随跳转，HTTPS 默认验证证书。"""
    target = urlsplit(base)
    connection = (
        http.client.HTTPSConnection
        if target.scheme == "https"
        else http.client.HTTPConnection
    )
    conn = connection(target.hostname, target.port, timeout=timeout)
    try:
        conn.request(
            "GET",
            path,
            headers={"User-Agent": "Xingji-Check/1.0", "Cache-Control": "no-cache"},
        )
        response = conn.getresponse()
        body = response.read(maximum + 1)
        if len(body) > maximum:
            raise ValueError("响应超过允许大小")
        return response.status, body
    finally:
        conn.close()


def healthy(base):
    try:
        status, body = fetch(base, "/api/health", 2 if base == LOCAL else 8, 4096)
        return status == 200 and json.loads(body) == {
            "service": "xingji",
            "status": "ok",
            "database": "ok",
        }
    except (OSError, ValueError, http.client.HTTPException):
        return False


def ssh_command():
    """独立的演示身份。只使用已核验的服务器公钥，不扫描主机或接受未知指纹。"""
    ssh, keygen = shutil.which("ssh"), shutil.which("ssh-keygen")
    if not ssh or not keygen:
        raise RuntimeError("请先安装 Windows OpenSSH 客户端")
    config = Path(os.environ["LOCALAPPDATA"]) / "FastAPIDemos" / "xingji"
    config.mkdir(parents=True, exist_ok=True)
    key, hosts = config / "demo_ed25519", config / "hostkeys"
    if not hosts.exists():
        with hosts.open("x", encoding="ascii", newline="\n") as handle:
            handle.write(HOST_KEY + "\n")
    if hosts.read_text("ascii").strip() != HOST_KEY:
        raise RuntimeError("服务器公钥与已核验记录不符，已取消公网转发")
    if not key.exists():
        subprocess.run(
            [
                keygen,
                "-q",
                "-t",
                "ed25519",
                "-C",
                "xingji-demo",
                "-N",
                "",
                "-f",
                str(key),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            creationflags=WINDOW,
        )
    args = [ssh, "-T", "-a", "-F", "none", "-i", str(key)]
    for option in (
        "BatchMode=yes",
        "IdentitiesOnly=yes",
        "IdentityAgent=none",
        "ExitOnForwardFailure=yes",
        "ConnectTimeout=12",
        "ServerAliveInterval=17",
        "ServerAliveCountMax=2",
        "StrictHostKeyChecking=yes",
        "HostKeyAlgorithms=ssh-ed25519",
        "GlobalKnownHostsFile=none",
        f'UserKnownHostsFile="{hosts.as_posix()}"',
    ):
        args.extend(["-o", option])
    return [*args, "-R", f"1:127.0.0.1:{PORT}", "nomatch@srv.us"]


def lock_file():
    import msvcrt

    file = LOCK.open("a+b")
    file.seek(0)
    try:
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        file.close()
        return None
    return file


def running():
    lock = lock_file()
    if lock is None:
        return True
    lock.close()
    return False


def save(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)


def report(message):
    save(STATUS, time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + message)


def child_job():
    """Windows 作业句柄随托管器一起关闭，异常退出也能回收服务及隧道子进程。"""
    from ctypes import wintypes as wt

    class Limits(ctypes.Structure):
        _fields_ = [
            ("time", ctypes.c_int64 * 2),
            ("flags", wt.DWORD),
            ("working_set", ctypes.c_size_t * 2),
            ("processes", wt.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wt.DWORD),
            ("scheduling", wt.DWORD),
            ("io", ctypes.c_uint64 * 6),
            ("memory", ctypes.c_size_t * 4),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wt.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(
        wt.HANDLE(job), 9, ctypes.byref(limits), ctypes.sizeof(limits)
    ):
        raise ctypes.WinError(ctypes.get_last_error())

    def start(command, **kwargs):
        child = subprocess.Popen(command, cwd=ROOT, creationflags=WINDOW, **kwargs)
        if not kernel.AssignProcessToJobObject(
            wt.HANDLE(job), wt.HANDLE(child._handle)
        ):
            error = ctypes.get_last_error()
            close_child(child)
            raise ctypes.WinError(error)
        return child

    return start


def close_child(child):
    if child is None:
        return
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    if child.stdin:
        child.stdin.close()


def receive(pipe, notices):
    with pipe:
        for raw in pipe:
            match = re.match(rb"^1:\s+(https://[a-z0-9]+\.srv\.us)(?:/|\s|$)", raw)
            if match:
                address = match[1].decode("ascii")
                if PUBLIC.fullmatch(address):
                    notices.put(address)


def wait(seconds, child=None):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if STOP.exists() or (child and child.poll() is not None):
            return
        time.sleep(0.25)


def forward(start, server, command):
    """等待分配地址，用外网 HTTPS 健康检查确认后才公布链接。"""
    notices = SimpleQueue()
    ssh = start(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    verified = False
    try:
        Thread(target=receive, args=(ssh.stdout, notices), daemon=True).start()
        deadline = time.monotonic() + 32
        url = ""
        while not STOP.exists() and ssh.poll() is None and server.poll() is None:
            try:
                url = notices.get(timeout=0.4)
                break
            except Empty:
                if time.monotonic() >= deadline:
                    break
        failures = 0
        next_test = 0
        while (
            url and not STOP.exists() and ssh.poll() is None and server.poll() is None
        ):
            if not healthy(LOCAL):
                break
            if time.monotonic() >= next_test:
                if healthy(url):
                    if (
                        ssh.poll() is not None
                        or server.poll() is not None
                        or STOP.exists()
                    ):
                        break
                    save(URL, url)
                    report(f"本机与公网均已通过检查\n{LOCAL}\n{url}")
                    failures, verified = 0, True
                else:
                    URL.unlink(missing_ok=True)
                    failures += 1
                    report(f"正在复查公网连接\n{LOCAL}")
                    if failures >= 3:
                        break
                next_test = time.monotonic() + (6 if failures else 40)
            wait(3, ssh)
    finally:
        close_child(ssh)
        URL.unlink(missing_ok=True)
    return verified


def supervise(public):
    lock = lock_file()
    if not lock:
        raise SystemExit("托管器已在运行，可使用 status 查看状态。")
    with lock:
        STOP.unlink(missing_ok=True)
        PUBLISH.unlink(missing_ok=True)
        URL.unlink(missing_ok=True)
        report("正在启动旅行规划")
        start = child_job()
        command, backoff = None, 3
        while not STOP.exists():
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    probe.bind(("127.0.0.1", PORT))
                except OSError:
                    report(f"端口 {PORT} 已占用，不转发已有服务，等待端口释放")
                    wait(6)
                    continue
            server = start(
                UVICORN,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={**os.environ, "PYTHONUTF8": "1"},
            )
            try:
                failures = 0
                while not STOP.exists() and server.poll() is None:
                    if not healthy(LOCAL):
                        failures += 1
                        if failures >= 12:
                            break
                        wait(1, server)
                        continue
                    failures = 0
                    if not public and not PUBLISH.exists():
                        report(f"本机正常\n{LOCAL}")
                        wait(3, server)
                        continue
                    public = True
                    report(f"本机正常，正在连接公网\n{LOCAL}")
                    try:
                        command = command or ssh_command()
                        if forward(start, server, command):
                            backoff = 3
                        note = "公网连接中断"
                    except RuntimeError as exc:
                        note = str(exc)
                    except (OSError, subprocess.SubprocessError) as exc:
                        note = f"公网连接失败（{type(exc).__name__}）"
                    if not STOP.exists():
                        report(f"{note}，{backoff} 秒后重试\n{LOCAL}")
                        wait(backoff, server)
                        backoff = min(60, backoff * 2)
            finally:
                close_child(server)
            if not STOP.exists():
                report("本机服务异常，5 秒后重启。请检查依赖和端口。")
                wait(5)
        PUBLISH.unlink(missing_ok=True)
        STOP.unlink(missing_ok=True)
        report("托管器已停止")


def start_background(public):
    if running():
        if public:
            PUBLISH.touch()
        print("托管器正在运行，使用 status 查看状态。")
        return
    command = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "run"]
    if public:
        command.append("--public")
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=WINDOW,
    )
    for _ in range(50):
        time.sleep(0.1)
        if process.poll() is not None:
            break
        if running():
            print(f"托管器已在后台启动，本机入口 {LOCAL}")
            if public:
                print("公网验证通过后，访问地址保存在 data/public_url.txt。")
            return
    raise SystemExit("启动失败，请运行 python tools/serve.py run 检查原因。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", nargs="?", default="start", choices=["start", "run", "stop", "status"]
    )
    parser.add_argument(
        "--public", action="store_true", help="允许将本旅行规划公开到 srv.us"
    )
    args = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("此托管器适用于 Windows。")
    DATA.mkdir(exist_ok=True)
    if args.action == "status":
        if not running():
            print("托管器未运行。")
        elif STATUS.exists():
            print(STATUS.read_text("utf-8").strip())
        else:
            print("托管器正在启动。")
    elif args.action == "stop":
        if running():
            STOP.touch()
            for _ in range(150):
                time.sleep(0.2)
                if not running():
                    break
            else:
                raise SystemExit("已请求停止，请稍后查看状态。")
        print("托管器已停止。")
    elif not importlib.util.find_spec("uvicorn"):
        raise SystemExit("请在本项目环境中安装 requirements.txt 所列依赖。")
    elif args.action == "start":
        start_background(args.public)
    else:
        try:
            supervise(args.public)
        except KeyboardInterrupt:
            print("已停止。")


if __name__ == "__main__":
    main()
