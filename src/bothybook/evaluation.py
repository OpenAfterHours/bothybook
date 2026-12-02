"""Measure whether a search returns all the evidence the team labelled."""
import argparse
import json
import math
import sqlite3
import tempfile
from datetime import date
from importlib.resources import files
from pathlib import Path
from statistics import median
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field

from .notes import FolderNotes
from .sources import Source, SourceType


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation: str = Field(pattern=r"^[^#\s]+#[1-9][0-9]*$")
    contains: str = Field(default="", description="Optional exact text inside the returned passage")


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1)
    required: list[Evidence]
    forbidden: list[Evidence] = Field(default_factory=list)
    source_type: SourceType | None = None
    effective_on: date | None = None


class Suite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vocabulary: list[list[str]] = Field(default_factory=list)
    sources: dict[str, Source] = Field(default_factory=dict)
    questions: list[Question] = Field(min_length=1)


def evaluate(store: FolderNotes, questions: list[Question], limit: int, aliases: dict[str, str]) -> dict:
    results = []
    times = []
    for case in questions:
        started = perf_counter()
        response = store.passages(case.query, limit, case.source_type, case.effective_on)
        times.append((perf_counter() - started) * 1000)
        hits = response["passages"]

        def found(label: Evidence) -> bool:
            prefix, _, section = label.citation.partition("#")
            citation = f"{aliases.get(prefix, prefix)}#{section}"
            return any(hit["citation"] == citation and label.contains in hit["text"] for hit in hits)

        missing = [label.model_dump() for label in case.required if not found(label)]
        forbidden = [label.model_dump() for label in case.forbidden if found(label)]
        passed = not missing and not forbidden and (bool(case.required) or not hits) and not response["unreadable_files"]
        results.append({"query": case.query, "passed": passed, "latency_ms": round(times[-1], 2),
                        "returned": [{key: hit[key] for key in ("citation", "location", "start", "end")} for hit in hits], "missing": missing,
                        "forbidden_found": forbidden, "unreadable_files": response["unreadable_files"]})
    passed = sum(case["passed"] for case in results)
    answerable = [result for result, case in zip(results, questions) if case.required]
    return {"k": limit, "passed": passed, "total": len(results),
            "all_evidence_at_k": (sum(not case["missing"] for case in answerable) / len(answerable)
                                  if answerable else None),
            "median_ms": round(median(times), 2), "p95_ms": round(sorted(times)[math.ceil(.95 * len(times)) - 1], 2),
            "questions": results}


def run_suite(suite: Suite, workspace: Path | None, limit: int) -> dict:
    if suite.sources:
        if workspace is not None:
            raise ValueError("A suite with sample sources runs in a temporary workspace. Omit --workspace.")
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "sample-team"
            folder.mkdir()
            store = FolderNotes(folder, passage_cache=Path(temporary) / "index.sqlite")
            if suite.vocabulary:
                (folder / "vocabulary.json").write_text(json.dumps(suite.vocabulary), encoding="utf-8")
            aliases = {}
            for name, source in suite.sources.items():
                preview = store.capture(source)
                aliases[name] = store.capture(source, preview["confirmation"])["id"]
            return evaluate(store, suite.questions, limit, aliases)
    if suite.vocabulary:
        raise ValueError("Put fixture vocabulary alongside sample sources. Live suites use the team vocabulary.")
    if workspace is None or not workspace.is_dir():
        raise ValueError("Supply the labelled team's existing folder with --workspace.")
    return evaluate(FolderNotes(workspace), suite.questions, limit, {})


def evaluate_main(argv):
    parser = argparse.ArgumentParser(prog="bothybook evaluate", description="Check labelled retrieval questions.")
    suites = parser.add_mutually_exclusive_group(required=True)
    suites.add_argument("suite", type=Path, nargs="?")
    suites.add_argument("--demo", action="store_true", help="Run the packaged sample questions")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args(argv)
    try:
        path = files("bothybook").joinpath("examples/retrieval.json") if args.demo else args.suite
        suite = Suite.model_validate_json(path.read_bytes())
        report = run_suite(suite, args.workspace, args.limit)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f"Could not run evaluation: {error}\n")
    print(json.dumps(report, indent=2))
    if report["passed"] != report["total"]:
        raise SystemExit(1)
