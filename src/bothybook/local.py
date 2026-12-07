import argparse
import hmac
import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing
from functools import partial
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from .mcp_tools import register_tools
from .notes import FolderNotes
from .settings import choose_folder, remembered_folder, settings_dir
from .skills import catalog, describe, instructions, personal_skills, team_skills


HOST = "127.0.0.1"
PORT = 8765


def local_token() -> str:
    directory = settings_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "connection.sqlite"
    path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS connection (id INTEGER PRIMARY KEY, token TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO connection VALUES (1, ?)", (secrets.token_urlsafe(32),))
        return db.execute("SELECT token FROM connection WHERE id=1").fetchone()[0]


def authenticated(app, token):
    expected = f"Bearer {token}".encode("ascii")

    async def dispatch(scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            supplied = request.headers.get("authorization", "").encode("latin-1")
            if not hmac.compare_digest(supplied, expected):
                response = PlainTextResponse("bothybook access token required.", status_code=401,
                                             headers={"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
        await app(scope, receive, send)

    return dispatch


def show_connection(url: str):
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("Connect to bothybook")
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Local MCP server address").pack(anchor="w")
    field = ttk.Entry(frame, width=48)
    field.insert(0, url)
    field.configure(state="readonly")
    field.pack(fill="x", pady=(4, 12))
    status = ttk.Label(frame, text="Use Streamable HTTP in your local agent.")

    def copy(value, message):
        window.clipboard_clear()
        window.clipboard_append(value)
        status.configure(text=message)

    ttk.Button(frame, text="Copy server address",
               command=lambda: copy(url, "Server address copied.")).pack(fill="x")
    ttk.Button(frame, text="Copy bearer token",
               command=lambda: copy(local_token(), "Token copied for your agent’s bearer token field.")).pack(fill="x")
    status.pack(anchor="w", pady=(10, 0))
    window.mainloop()


async def local_notes(operation, workspace: Path | None = None):
    folder = workspace or remembered_folder()
    if folder is None or not folder.is_dir():
        raise ValueError("Choose your team folder using bothybook setup.")
    return FolderNotes(folder)


def main():
    if sys.argv[1:2] == ["import"]:
        from .ingest import import_main
        return import_main(sys.argv[2:])
    if sys.argv[1:2] == ["evaluate"]:
        from .evaluation import evaluate_main
        return evaluate_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description="bothybook local MCP server",
                                     epilog="Use bothybook import --help or bothybook evaluate --help for file capture and retrieval checks.")
    parser.add_argument("mode", choices=["serve", "stdio", "setup", "connect"], nargs="?", default="serve",
                        help="serve (default) starts local HTTP, stdio is launched by an agent")
    parser.add_argument("--port", type=int, default=PORT, help="Local HTTP port (default 8765)")
    parser.add_argument("--workspace", type=Path, help="Use this team folder for this server process")
    parser.add_argument("--skills-dir", type=Path, action="append", default=[], metavar="PATH",
                        help="Also load personal skills from this folder (repeatable)")
    args = parser.parse_args()
    if args.workspace is not None:
        if args.mode not in {"stdio", "serve"}:
            parser.error("--workspace applies to the stdio or serve process.")
        args.workspace = args.workspace.resolve()
        if not args.workspace.is_dir():
            parser.error("--workspace must be an existing team folder.")
    if args.skills_dir:
        if args.mode not in {"stdio", "serve"}:
            parser.error("--skills-dir applies to the stdio or serve process.")
        args.skills_dir = [folder.resolve() for folder in args.skills_dir]
        if not all(folder.is_dir() for folder in args.skills_dir):
            parser.error("--skills-dir must be an existing folder.")
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port from 1 to 65535.")
    if args.mode == "setup":
        choose_folder()
        return
    url = f"http://{HOST}:{args.port}/mcp"
    if args.mode == "connect":
        show_connection(url)
        return
    if args.mode == "serve":
        selected = args.workspace or remembered_folder()
        if selected is None or not selected.is_dir():
            choose_folder()
    # Personal skills are read once at startup. Team skills are read again on every call.
    personal = personal_skills([settings_dir() / "skills", *args.skills_dir])
    workspace = args.workspace or remembered_folder()
    team, team_skipped = team_skills(workspace) if workspace is not None and workspace.is_dir() else ([], [])
    skills, skipped = catalog(personal, team, team_skipped)
    if skipped or any(skill.origin != "bundled" for skill in skills):
        print(describe(skills, skipped), file=sys.stderr)
    mcp = FastMCP(
        "bothybook", host=HOST, port=args.port, stateless_http=True, json_response=True,
        instructions=instructions(skills),
        transport_security=TransportSecuritySettings(
            allowed_hosts=[f"{HOST}:{args.port}", f"localhost:{args.port}"],
            allowed_origins=[f"http://{HOST}:{args.port}", f"http://localhost:{args.port}"],
        ),
    )
    register_tools(mcp, partial(local_notes, workspace=args.workspace), personal, team)
    if args.mode == "stdio":
        mcp.run(transport="stdio")
        return
    app = authenticated(mcp.streamable_http_app(), local_token())
    print(f"bothybook: {url}\nOpen the connection window with the same command followed by 'connect'."
          "\nKeep this terminal open while using HTTP. Press Ctrl+C to stop.", file=sys.stderr)
    window = None
    has_desktop = sys.platform in {"win32", "darwin"} or os.environ.get("DISPLAY")
    if sys.stderr.isatty() and has_desktop:
        window = subprocess.Popen([sys.executable, "-m", "bothybook", "connect",
                                   "--port", str(args.port)])
    try:
        uvicorn.run(app, host=HOST, port=args.port, access_log=False)
    finally:
        if window is not None and window.poll() is None:
            window.terminate()
            window.wait()
