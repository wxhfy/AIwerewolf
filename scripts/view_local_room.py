"""Open a local CLI / pre-ownership room in a single browser. Requires trusted DB access."""

import argparse
import os
import webbrowser
from uuid import UUID


def require_local_database() -> None:
    # Keep the launcher and viewer on the same local database, including when a .env exists.
    os.environ["AIWEREWOLF_SKIP_DOTENV"] = "true"
    if os.getenv("DATABASE_URL"):
        raise SystemExit("本机房间绑定仅用于 SQLite 预览。")


def open_room(web: str, room_id: str) -> None:
    from backend.application.matches.local_room import issue_invite
    from backend.application.matches.rooms import catalog

    ticket = issue_invite(room_id)
    # The fragment is stripped by the app before any network request and never printed.
    url = f"{web}/room/{room_id}/play?mode=ai"
    if ticket:
        url += f"#local={ticket}"
    else:
        try:
            catalog.get_room(room_id)
        except KeyError:
            raise SystemExit("本机未找到该房间，请核对房间编号与 SQLite 路径。") from None
        print("房间已绑定，请使用首次绑定的浏览器查看。", flush=True)
    try:
        opened = webbrowser.open(url)
    except (webbrowser.Error, OSError):
        opened = False
    if not opened:
        raise SystemExit("无法打开本机浏览器。请检查默认浏览器后重新运行。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("room", type=UUID)
    parser.add_argument("--port", type=int, default=3001)
    args = parser.parse_args()
    require_local_database()
    from backend.db.database import init_db

    init_db()
    open_room(f"http://127.0.0.1:{args.port}", str(args.room))


if __name__ == "__main__":
    main()
