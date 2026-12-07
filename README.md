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

For a headless client such as Codex, point the process at an existing team folder with `uvx --from . bothybook stdio --workspace "/data/Finance"`. Each server serves its configured folder. A channel agent can be given its own team folder using the same command. To load personal skills kept outside bothybook's settings folder, add `--skills-dir` and the folder. See [Add your own skills](#add-your-own-skills).

### What the agent can do

| Tool | Result |
|---|---|
| `publish_note(title, body)` | Saves a new Markdown note and returns its stable ID and relative file path. |
| `search_notes(query, limit)` | Finds notes by title or body and returns IDs, titles, excerpts and relative paths. |
| `read_note(note_id)` | Returns the contents and citation for that note in the caller’s workspace. |
| `capture_source(source, confirmation?)` | Previews the exact selection and destination. Repeating the call with the preview confirmation saves it and returns section citations. |
| `search_passages(query, limit?, source_type?, effective_on?)` | Searches captured sources and existing notes, returning ranked evidence, context, related citations and any unreadable files. |
| `read_passage(citation)` | Opens the complete shared section, its original location, effective dates, decisions, procedures and omissions. |
| `list_skills()` | Lists the skills for this workspace from bothybook, the user and the team, and explains any it skipped. |
| `read_skill(name)` | Returns a skill's `SKILL.md` guidance. |

The local adapter stores each new note in its own file under `notes/`. Existing pilot filenames and IDs remain readable. Each publish creates a fresh note. Revision history, named checkpoints and querying Parquet/DuckLake are planned extensions.

### Capture a decision from a meeting or email

Ask your agent, “Share just the launch decision from this email with the Launch team. Show me what will be shared.” The agent supplies the selected text and a source location to `capture_source`. For example, the following input previews one excerpt.

```json
{
  "source": {
    "title": "Launch date decision",
    "source_type": "email",
    "sections": [{
      "location": "Launch thread, 9 January 2026, 10:15 UTC",
      "text": "We will ship after the billing migration is complete.",
      "decision": "Defer launch until the billing migration completes."
    }]
  }
}
```

Show the user the workspace, selected text, interpretations and any omissions from the preview. After they choose to share it, call the tool again with the same source and the returned confirmation. Changing either the material or the workspace invalidates the confirmation. Retries with identical content return the same citations. A colleague can read the shared excerpt even if the original email is private.

Use one section per cited excerpt. A location can be a page, timestamp, message permalink or other identifier for the original material. A section can include a team-authored `decision` or `procedure` and a list of `related` citations from previous captures or passage searches. For example, a reporting decision can link the regulatory clause to the runbook that implements it. Each citation opens in the caller’s authorised space.

Clients with a selected file can call the same `capture_source` tool with `filename` and `content_base64` in the `source` object. The service extracts the file and previews the shared text. For large files on your machine, the CLI reads the file directly. Preview it, then repeat with the confirmation.

```console
bothybook import quarter-close.pdf --workspace "/data/Finance" --type guidance --effective-from 2025-01-01
bothybook import quarter-close.pdf --workspace "/data/Finance" --type guidance --effective-from 2025-01-01 --confirm <confirmation>
```

The importer accepts UTF-8 text and Markdown, timed VTT/SRT transcripts, EML email, DOCX body paragraphs and tables, and PDFs with extractable text. It retains page numbers, paragraph numbers, timestamps or the email date as available. Check the preview for missing text, attachments and unsupported content. Scanned pages require external OCR. For a private document, use the agent’s selected-excerpt workflow to share only the intended passages. The importer saves captured text and citations in `sources/` as portable JSON. Import a revised selection as a new capture to preserve earlier citations.

### Find evidence for a question

Use `search_passages` for questions such as “Why do we reconcile RWA at quarter-end?” The device-local SQLite FTS5 index ranks passages with BM25, English stemming and team vocabulary. When a question names a control such as `K7`, results must match that identifier or a configured synonym. The results include offsets into the source section, nearby text and attached interpretations. Use `read_passage` to see the full section or follow a related citation. A source may have multiple matching passages.

A new workspace starts with an empty vocabulary. The finance demo supplies its own RWA mapping. Teams that used the earlier global aliases can retain them by adding `[["RWA", "risk-weighted assets"], ["reconcile", "reconciliation"]]` to the team's `vocabulary.json`. Existing synonym groups in that file continue to work. A different team can define the same acronym differently. To restrict evidence to a category, set `source_type` to a value such as `regulation`, `guidance` or `runbook`. To ask an as-of question, set `effective_on` to an ISO date. Validity begins on `effective_from` and ends **before** `effective_until`. An omitted bound is open. Undated results include null bounds so the agent can identify them.

Passage search checks the shared files for changes on each query and caches passages separately under `bothybook/passages-v1` in the device cache. With a read-only cache, it builds the index in memory for that search. Changed or unreadable captures are reported by filename. Results reflect the files that have synced to this device.

### Help an agent with unfamiliar team terminology

The portable skill teaches the agent to start with the user's words, read the evidence, and try up to two follow-up searches using terminology it discovers. For example, a meeting might explain that Project Lantern refers to the billing migration. The agent can use that phrase to find the runbook, then cite both the meeting and the procedure. [Find team evidence](src/bothybook/skills/find-team-evidence/SKILL.md)

For a file-based skill client, copy the `find-team-evidence` folder into the client's skills directory. The wheel also includes the same file. On the current MCP 1.x server clients can list and read it as the Markdown resource `skill://find-team-evidence/SKILL.md`, or call `read_skill`. This uses standard resource discovery. Clients control skill activation. Tool-only clients get the essential guidance in the `search_passages` description.

An agent can offer to save a team-confirmed definition with `capture_source`. Use a source of type `glossary`, set `defines` to e.g. `{"term": "Lantern", "meaning": "billing migration"}`, and supply one section quoting the definition with its source citation in `related`. Preview and confirm just as for other captures. Bothybook verifies the quote in the current workspace and inherits the cited section's location and effective dates. Each approved definition syncs as its own source. Searches return the applicable glossary citations in `matched_definitions`, even when a source-type filter restricts the passages. If several definitions apply, the agent can inspect them and ask for clarification. Removing a glossary capture from the team folder retires that saved mapping on the next search.

### Add your own skills

A skill is a folder. It can hold `SKILL.md` guidance that tells agents how your team works, an `extractor.json` that converts a file type when it is imported, or both. bothybook looks for skills in three places.

| Source | Location | May contain |
|---|---|---|
| bothybook | Included in the package | Guidance |
| Your team | `skills/<name>/` in the team folder, which syncs with it | Guidance only |
| You | `skills/<name>/` in bothybook's settings folder (`%LOCALAPPDATA%\TeamMemory\skills` on Windows, `~/.config/TeamMemory/skills` elsewhere) and in each folder given with `--skills-dir` | Guidance and extractors |

Team skills come with the team folder, so `--workspace` needs no extra flag. Use `--skills-dir` for personal skills kept elsewhere, for example `uvx bothybook stdio --workspace "C:\Shared\Finance" --skills-dir "C:\Users\me\bothy-skills"`. The flag can be repeated. `bothybook import` accepts it too.

Name a skill folder with lowercase letters, digits and hyphens. Start `SKILL.md` with front matter whose `description` tells an agent when to use the skill. `name` is optional and must match the folder name.

```markdown
---
name: quarter-close
description: Close the quarter the Finance team's way. Use for quarter-end reconciliation or sign-off questions.
---

# Quarter close

1. Search runbooks for the current close checklist with `search_passages`.
```

The server's instructions list the skills it finds at startup. Those skills are also `skill://<name>/SKILL.md` resources. `list_skills` and `read_skill` work in tool-only clients and include team skills as soon as they sync. Restart bothybook after changing a personal skill. An agent-managed stdio server restarts with each agent session.

When two skills share a name, bothybook keeps its own first, then yours (the settings folder, then each `--skills-dir` in order), then the team's. `list_skills` reports each skipped skill and the reason. So does the startup message in the terminal or the agent's server log. Team skills guide every colleague's agent, so anyone who can edit the team folder can change that guidance.

#### Convert files with an extractor

An extractor runs a command of your choice when a file of a listed type is imported with `bothybook import` or shared through `capture_source`. Use one to turn PDFs into Markdown with headings, or to read a file type that bothybook doesn't support. Put `extractor.json` in a personal skill folder.

```json
{"handles": [".pdf"], "command": ["uv", "run", "--script", "convert.py", "{input}", "{output}"], "timeout": 300}
```

The script declares its own dependencies, so `uv` runs it in its own environment, not bothybook's.

```python
# /// script
# dependencies = ["pymupdf4llm"]
# ///
import sys
from pathlib import Path

import pymupdf4llm

Path(sys.argv[2]).write_text(pymupdf4llm.to_markdown(sys.argv[1]), encoding="utf-8")
```

- **Running the command.** bothybook replaces `{input}` with the path to a temporary copy of the file. It runs the command from the skill folder, without a shell, using your usual `PATH` rather than bothybook's uvx environment. A program name that starts with `.` or contains a slash is relative to the skill folder.
- **Returning the result.** Write UTF-8 to the `{output}` path. Without `{output}`, print the result to standard output instead. Prefer `{output}`, because converters often print warnings to standard output.
- **Markdown output.** By default bothybook splits the result at its `#` headings. A section's location is the file name followed by its trail of headings, such as `quarter-close.pdf, Quarter close > Variance review`.
- **JSON output.** Set `"output": "json"` to choose the sections yourself. Write `{"sections": [{"location": "page 4, §3.2", "text": "..."}], "omissions": ["page 5: chart not transcribed"]}`.
- **When it fails.** bothybook stops a command that runs past `timeout` seconds (120 by default), and anything it started. If the command fails, times out or produces no usable text, bothybook uses its built-in reader for that file type and says so in the preview. The command's error output goes to the terminal or the agent's server log. A file type with no built-in reader fails to import.
- **Recording it.** The preview and the saved capture name the extractor in `extracted_by`. A colleague without the same extractor gets different sections and citations for the same file.
- **Staying consistent.** Confirming an import runs the command again, and the result must match the preview. Write the same output for the same file every time.

Extractors only run from personal skill folders. bothybook never runs an `extractor.json` from the team folder, because anyone who can edit that folder could then run programs on every colleague's computer. `list_skills` reports such a skill as skipped, and any `SKILL.md` beside it is still served.

### Measure retrieval on team questions

Run the seven bundled sample questions against a disposable team folder.

```console
bothybook evaluate --demo --limit 3
```

For a real team, collect questions in the team’s own words and have a reviewer mark **every** section needed for an answer. Copy citations from `read_passage` or the capture receipt. Include a short verbatim `contains` string when the required evidence is a specific clause in a long section.

```json
{
  "questions": [{
    "query": "Which reconciliation applies at this close?",
    "effective_on": "2025-03-31",
    "required": [{"citation": "<guidance citation>", "contains": "variance explanation"},
                 {"citation": "<runbook citation>"}],
    "forbidden": [{"citation": "<superseded guidance citation>"}]
  }, {
    "query": "What is the policy for a topic absent from our sources?",
    "required": []
  }]
}
```

Run `bothybook evaluate questions.json --workspace "/data/Finance" --limit 5`. The JSON report lists the returned citations, missed evidence and forbidden hits for each question. `all_evidence_at_k` is the fraction of answerable questions for which **every** required passage appears in the first K. Empty required lists expect zero results. Median and p95 latency include the file refresh and any indexing during each search. The command exits with status 1 for a failed question and 2 for an invalid suite or setup failure.

### Local search

The desktop app and `search_notes` share a SQLite FTS5 index. Search for a word, part of a word, or a literal phrase. Matches ignore case. FTS5 gives title matches extra weight and uses the newest note ID to break ties. One- and two-character queries such as `K7` search the cached text directly. An empty query lists the newest notes.

The first search indexes the Markdown files already on this device. Each later search checks file metadata, reads new or changed notes, and drops entries for deleted or unreadable files. A colleague’s edit becomes searchable as soon as it syncs locally and you search again.

Each workspace has a separate, rebuildable index containing note text under `bothybook/search-v1` in the device’s cache directory (`LOCALAPPDATA`, `XDG_CACHE_HOME`, or `~/.cache`). Deleting the index while the app is closed causes the next search to rebuild it from Markdown. On systems where the cache is unavailable or SQLite lacks the FTS5 trigram tokenizer, bothybook uses its original newest-first file scan.

## Future paid hosting

The intended managed experience is a single HTTPS MCP address: a team owner subscribes, connects storage and invites colleagues. Colleagues sign in from their agent and can use the same tools without installing Python or keeping a laptop server running.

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

### Releasing

Releases go to [PyPI](https://pypi.org/project/bothybook/) through the Release workflow (`.github/workflows/workflow.yml`), which PyPI trusts as the package's publisher. In Claude Code, run `/release` with `patch`, `minor`, `major` or an explicit version such as `0.2.0`. Without Claude Code, open Actions → Release → Run workflow on `main` and enter the same value. In one run, the workflow tests `main`, sets the version in `pyproject.toml`, commits and tags `vX.Y.Z`, publishes the sdist and wheel, and creates the GitHub release. It releases what is on `main`, so merge changes first.
