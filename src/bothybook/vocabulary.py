"""Expand passage queries using this workspace's vocabulary and cited definitions."""
import json
import re
import sqlite3
from pathlib import Path


_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def words(text: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(text.casefold()))


def contains_phrase(tokens: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    return bool(phrase) and any(tokens[i:i + len(phrase)] == phrase for i in range(len(tokens)))


_STOP = set("a an and are as at be before by can do does for from how i in is it of on or our should that the their this to we what when where which who why with".split())


def vocabulary(workspace: Path) -> list[list[str]]:
    path = workspace / "vocabulary.json"
    if path.is_symlink():
        raise ValueError("vocabulary.json must be a team file.")
    try:
        extra = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(extra, list) or not all(
        isinstance(group, list) and len(group) >= 2 and
        all(isinstance(alias, str) and words(alias) for alias in group) for group in extra
    ):
        raise ValueError("Use a list of synonym groups in vocabulary.json.")
    return extra


def query_expression(query: str, aliases: list[list[str]], definitions: list[sqlite3.Row]) -> tuple[str, list[dict]]:
    folded = query.casefold()
    tokens = words(folded)
    phrases = {(word,) for word in tokens if word not in _STOP}
    # A query naming K7 or CRR-42 should never substitute a different control.
    identifiers = {
        words(token) for token in re.findall(r"[^\W_]+(?:[-./_][^\W_]+)*", folded)
        if any(char.isalpha() for char in token) and any(char.isdigit() for char in token)
    }
    matched = []

    def expand(group):
        variants = [words(alias) for alias in group]
        if not any(contains_phrase(tokens, variant) for variant in variants):
            return False
        phrases.update(variants)
        if identifiers.intersection(variants):
            identifiers.update(variants)
        return True

    for group in aliases:
        expand(group)
    for row in definitions:
        if expand((row["term"], row["meaning"])):
            matched.append({"term": row["term"], "meaning": row["meaning"], "citation": row["id"] + "#1"})

    def disjunction(terms):
        return " OR ".join('"' + " ".join(term) + '"' for term in sorted(terms))

    expression = disjunction(phrases)
    if identifiers:
        expression = f"({disjunction(identifiers)}) AND ({expression})"
    return expression, matched
