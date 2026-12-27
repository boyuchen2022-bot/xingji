"""执行 python -m app.seed 初始化三套独立的演示行程。"""

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

from . import core, trips

_ROLES = (("reader", "editor"), ("admin", "admin"), ("visitor", "viewer"))


def seed() -> bool:
    """已初始化时保留本地凭据和全部个人行程。"""
    core.init()
    trips.init()
    destination = core.db_path().with_name("accounts.txt")
    created = False
    try:
        with core.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            names = db.execute(
                "SELECT username FROM users WHERE username IN (?, ?, ?)",
                tuple(name for name, _ in _ROLES),
            ).fetchall()
            if len(names) == len(_ROLES):
                return False
            if names or destination.exists():
                raise RuntimeError(
                    "用户名或账号文件已存在，未覆盖原有数据。请核对数据库路径。"
                )
            rows = ["username\trole\tpassword"]
            for name, role in _ROLES:
                password = secrets.token_urlsafe(18)
                uid = db.execute(
                    "INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)",
                    (name, core.hash_password(password), role),
                ).lastrowid
                trips.insert_samples(db, uid)
                rows.append(f"{name}\t{role}\t{password}")
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created = True
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
                output.write("\n".join(rows) + "\n")
    except Exception:
        if created:
            destination.unlink(missing_ok=True)
        raise
    return True


if __name__ == "__main__":
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    if seed():
        print("行程初始化成功。请妥善保管数据库同目录下的 accounts.txt。")
    else:
        print("已有演示账号，保留原始数据和登录信息。")
