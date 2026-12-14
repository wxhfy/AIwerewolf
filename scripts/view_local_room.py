"""Open a local CLI / pre-ownership room in a single browser. Requires trusted DB access."""

import argparse
import webbrowser
from uuid import UUID


def open_room(web: str, room_id: str) -> None:
    from backend.application.matches.local_room import issue_invite

    ticket = issue_invite(room_id)
    # The fragment is stripped by the app before any network request and never printed.
    url = f"{web}/room/{room_id}/play?mode=ai"
    if ticket:
        url += f"#local={ticket}"
    if not webbrowser.open(url):
        raise SystemExit("无法打开本机浏览器。请检查默认浏览器后重新运行。")


if __name__ == "__main__":
    import os

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("room", type=UUID)
    parser.add_argument("--port", type=int, default=3001)
    args = parser.parse_args()
    if os.getenv("DATABASE_URL"):
        raise SystemExit("旧房绑定仅用于本机 SQLite 预览。")
    from backend.db.database import init_db

    init_db()
    open_room(f"http://127.0.0.1:{args.port}", str(args.room))
