"""在 Windows 受信任部署副本中，用 post-merge 在更新后测试并重启已托管服务。"""

import os
import subprocess
import sys
import time

if __package__:
    from . import serve
else:
    import serve


def run(args):
    subprocess.run(
        [sys.executable, "-B", "-X", "utf8", *args], cwd=serve.ROOT, check=True
    )


def main():
    if os.name != "nt":
        raise SystemExit("此脚本适用于 Windows。")
    branch = subprocess.check_output(
        ["git", "branch", "--show-current"], cwd=serve.ROOT, text=True
    ).strip()
    if branch != "main" or not serve.DATA.exists() or not serve.running():
        print("仅自动更新 main 分支上已启动的行迹服务。")
        return
    if not serve.healthy(serve.LOCAL):
        raise SystemExit("本机健康检查异常，未重启。")
    public = serve.URL.is_file() and bool(
        serve.PUBLIC.fullmatch(serve.URL.read_text("utf-8").strip())
    )
    run(["-m", "pytest", "-q"])
    run(["-m", "ruff", "check", "app", "tools", "tests"])
    if not serve.running():
        return
    run(["tools/serve.py", "stop"])
    run(["tools/serve.py", "start"] + (["--public"] if public else []))
    for _ in range(45):
        if serve.healthy(serve.LOCAL) and (not public or serve.URL.exists()):
            print("已重新启动。运行 python tools/serve.py status 查看入口。")
            return
        time.sleep(1)
    raise SystemExit("重启后未能确认可用状态，请查看 data/service_status.txt。")


if __name__ == "__main__":
    main()
