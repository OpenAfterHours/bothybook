---
name: find-team-evidence
description: Find and cite evidence in a bothybook team workspace when a question involves unfamiliar terminology, project names, decisions, or procedures.
---

# Find team evidence

1. Call `search_passages` with the user's wording in the selected workspace. Keep exact identifiers and the requested `effective_on` date throughout. Start across source types when the question could need both an explanation and a procedure.
2. Open the strongest citations with `read_passage`. Identify which parts of the question the passages support. Read relevant `related` citations. A `matched_definitions` entry points to a team-confirmed glossary selection and its original evidence.
3. If evidence is missing, use the team's own wording from a passage for a follow-up search. For example, a meeting may name an initiative and spell out its operational name, while the runbook uses only the operational name. Narrow to `source_type="runbook"` when looking for its procedure. If the first search is empty, a possible expansion can be a search lead.
4. Use up to three searches in total for the question. Stop sooner when the evidence is sufficient. Verify each expansion against a cited passage. If different meanings fit and choosing one would change the answer, show the alternatives and ask which the user means.
5. Answer with the citation for each supported claim. Distinguish the team's interpretation from quoted guidance. Identify missing evidence, conflicting sources or unreadable files that affect the answer.

## Remember a definition

When a team source explicitly defines a term, offer to remember that meaning in this workspace. The user decides whether to share it. A guess or two words occurring near one another is insufficient evidence.

Use `capture_source` with a `glossary` source. Set `title`, set `defines` to an object containing `term` and `meaning`, and supply one section with the verbatim definition, its `location`, and the supporting citation in `related`. Show the returned preview, including its workspace and quote. On approval, repeat the call with the same source and the preview's confirmation. The saved definition can then expand future searches in this workspace.
