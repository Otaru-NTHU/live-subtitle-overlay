"""Store an engine API key in the OS keychain.

    uv run python -m core.tools.set_key deepl
    uv run python -m core.tools.set_key deepl --delete
"""

from __future__ import annotations

import argparse
import getpass

from core.secrets import delete_key, has_key, set_key


def main() -> None:
    p = argparse.ArgumentParser(prog="core.tools.set_key")
    p.add_argument("engine", help="engine name, e.g. deepl")
    p.add_argument("--delete", action="store_true")
    args = p.parse_args()
    if args.delete:
        delete_key(args.engine)
        print(f"已刪除 {args.engine} 的金鑰")
        return
    value = getpass.getpass(f"{args.engine} API 金鑰（輸入時不會顯示）：").strip()
    if not value:
        print("未輸入，取消")
        return
    set_key(args.engine, value)
    print(f"已存入系統鑰匙圈：{args.engine}（{'成功' if has_key(args.engine) else '失敗'}）")


if __name__ == "__main__":
    main()
