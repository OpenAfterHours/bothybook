# bothybook

Shared team memory for the agents you already use. Ask your agent to save a handover in a team folder. A colleague can search for it from another agent and follow the citation back to the original Markdown file.

## Run locally

From a checkout, run:

```console
uvx --from . bothybook
```

Once bothybook is distributed on your Python package index, the command is `uvx bothybook`. A downloaded wheel also works with `uvx --from <wheel-path> bothybook`. Python 3.10 or later is required. The local service runs independently of a bothybook account, subscription or hosted endpoint.

1. Pick your existing synced team folder. The first launch opens a folder picker and remembers your choice. Existing Team Memory pilot users keep their current folder and notes. Run `bothybook setup` through the same launcher to change it.
2. Connect a desktop agent to `http://127.0.0.1:8765/mcp` using Streamable HTTP. In an interactive Windows terminal, the connection window lets you copy the URL and personal bearer token. For a client that accepts headers, use `Authorization: Bearer <token>` in your personal settings. The `connect` command reopens the window. Keep the terminal open while using this transport.
3. Ask the agent to “Save a team note titled Pilot handover saying we use checklist K7.” Once OneDrive syncs, ask a colleague’s agent to “Find the handover about K7 and show me its source.”

Both laptops point to their own synced copy of the same SharePoint folder. The local process uses ordinary files and the employee’s existing OneDrive connection. A successful publish confirms the write on that laptop. The colleague can retrieve the note once their copy arrives.

### Agent-managed startup

Choose the folder once, then add a command/stdio MCP server in the local agent. From an installed distribution, use command `uvx` with arguments `bothybook`, `stdio`. For a checkout, use arguments `--from`, the absolute checkout path, `bothybook`, `stdio`. The agent starts the process as needed. This mode uses pipes and needs no port or token.

Where pip is available, install the package in your usual environment with `python -m pip install .` or install the downloaded wheel. Run `python -m bothybook` for HTTP or `python -m bothybook stdio` for agent-managed startup. The desktop and folder picker use Tk. The desktop notes window can also be opened from the source checkout by double-clicking `desktop/bothybook.pyw` with standard Windows Python.

### What the agent can do

| Tool | Result |
|---|---|
| `publish_note(title, body)` | Saves a new Markdown note and returns its stable ID and relative file path. |
| `search_notes(query, limit)` | Finds notes by title or body and returns IDs, titles, excerpts and relative paths. |
| `read_note(note_id)` | Returns the contents and citation for that note in the caller’s workspace. |

The local adapter stores each new note in its own file under `notes/`. Existing pilot filenames and IDs remain readable. Each publish creates a fresh note. Revision history, named checkpoints and querying Parquet/DuckLake are planned extensions.

### Local search

The desktop app and `search_notes` share a SQLite FTS5 index. Search for a word, part of a word, or a literal phrase. Matches ignore case. FTS5 gives title matches extra weight and uses the newest note ID to break ties. One- and two-character queries such as `K7` search the cached text directly. An empty query lists the newest notes.

The first search indexes the Markdown files already on this device. Each later search checks file metadata, reads new or changed notes, and drops entries for deleted or unreadable files. A colleague’s edit becomes searchable as soon as it syncs locally and you search again.

Each workspace has a separate, rebuildable index containing note text under `bothybook/search-v1` in the device’s cache directory (`LOCALAPPDATA`, `XDG_CACHE_HOME`, or `~/.cache`). Deleting the index while the app is closed causes the next search to rebuild it from Markdown. On systems where the cache is unavailable or SQLite lacks the FTS5 trigram tokenizer, bothybook uses its original newest-first file scan.

## Future paid hosting

The intended managed experience is a single HTTPS MCP address: a team owner subscribes, connects storage and invites colleagues. Colleagues sign in from their agent and can use the same three tools without installing Python or keeping a laptop server running.

The initial project includes a hosted ASGI application factory and the shared tools. The managed product still needs an identity provider, membership and subscription records, a storage connector and deployment.

| Responsibility | Local implementation | Managed service integration |
|---|---|---|
| MCP operations | `mcp_tools.register_tools` | Same implementation and tool schemas |
| Workspace selection | Saved folder on this device | Resolve the workspace from the authenticated account and its authorised context on every tool call |
| Storage | `FolderNotes` reads and writes Markdown | Provide a workspace-scoped `NoteStore` using the selected backend |
| Access | Local process or loopback bearer token | Supply an OAuth token verifier and workspace authorisation callback to `hosted.create_hosted_app` |
| Payment | Local startup has no billing dependency | The host checks a current entitlement alongside membership and read/write permissions |

The factory requires a public HTTPS resource URL ending in `/mcp`, an HTTPS issuer, a verifier and a callback. The verifier is responsible for signature, issuer, expiry and resource audience. The callback receives the verified token and requested operation. It returns a store for one authorised workspace or raises an access error. It runs before searches, reads and writes so a change of access takes effect on the next call. The hosted module does not import desktop settings, Tk or local credentials. MCP clients can discover the hosted resource’s OAuth metadata. [MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)

The first hosted connector will need provider-side access to the team’s storage. A user’s synced C: drive is available to their local process. A hosted worker can use a delegated provider API, a team-configured bucket or a separately authorised bridge. The choice of billing provider and cloud remains open.

## Development

```console
uv run python -m unittest discover -s tests -v
uv build
```

CI builds the distribution and launches its wheel through `uvx` on Windows and Linux. The tests exercise pilot-note compatibility, MCP discovery and publishing, authenticated workspace separation and entitlement withdrawal using test accounts. The hosted tests run in-process with a test verifier and storage adapter. No deployment or billing account is required.
