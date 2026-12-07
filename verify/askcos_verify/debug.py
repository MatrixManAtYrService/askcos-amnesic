"""A debug recording from a tab, as the files the comparisons read.

The amnesic view's debug recording (`web/runtime/tab.mjs`) keeps every
request the frontend made of the gateway and every question the gateway put
to a module, in order, refusals and failures included. This turns one into:

- `callees.jsonl` — one `modules/expand_one` `Request` per expansion: the
  options and the recording of what the models, the filter, the scorer and
  the catalogue answered. The format `live-expand-run` and upstream's
  recorder write, so `live.read_callees` reads it and a tab's expansions can
  be laid beside upstream's answer for answer.
- `answers.jsonl` — the `Answer` each of those gave, line for line.
- `searches.jsonl` — each search's planner, complete request and answer, the
  request being what `mcts-run` and `retro-star-run` replay.
- `calls.jsonl` — what the frontend asked and was told: method, path, status,
  the reason when it was not answered, how long.

An expansion asked twice in the same words is written once. A search's
expansions are among the callees: the search was told them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FORMAT = "amnesic-debug"
VERSION = 1


class Unreadable(ValueError):
    pass


def read(path: Path | str) -> dict[str, Any]:
    """The recording, or `Unreadable` saying what is wrong with the file."""
    try:
        made = json.loads(Path(path).read_text())
    except json.JSONDecodeError as e:
        raise Unreadable(f"{path} is not JSON: {e}") from e
    if not isinstance(made, dict) or made.get("format") != FORMAT:
        raise Unreadable(f"{path} is not a debug recording (format {FORMAT!r})")
    if made.get("version") != VERSION:
        raise Unreadable(f"{path} is version {made.get('version')}; this reads {VERSION}")
    if not isinstance(made.get("events"), list):
        raise Unreadable(f"{path} has no list of events")
    return made


def _modules(recording: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [
        event
        for event in recording["events"]
        if event.get("kind") == "module" and event.get("name") == name and "result" in event
    ]


def expansions(recording: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(request, answer) for every distinct expansion, in the order first seen.

    One asked by One Step and one a search was told are the same thing here.
    """
    seen: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    def keep(request: dict[str, Any], text: str) -> None:
        key = json.dumps(
            {"smiles": request.get("smiles"), "options": request.get("options")}, sort_keys=True
        )
        seen.setdefault(key, (request, json.loads(text)))

    for event in recording["events"]:
        if event.get("kind") != "module" or "result" not in event:
            continue
        result = event["result"]
        if event.get("name") == "expand":
            keep(result["request"], result["text"])
        elif event.get("name") == "search":
            for smiles, request in (result.get("expansions") or {}).items():
                keep(request, result["expansionTexts"][smiles])
    return list(seen.values())


def searches(recording: dict[str, Any]) -> list[dict[str, Any]]:
    """Each live search: its planner, the complete request, and the answer."""
    return [
        {
            "planner": event["args"][0],
            "request": event["result"]["request"],
            "answer": json.loads(event["result"]["text"]),
            "ms": event.get("ms"),
        }
        for event in _modules(recording, "search")
    ]


def calls(recording: dict[str, Any]) -> list[dict[str, Any]]:
    """What the frontend asked the gateway, and how each ended."""
    out = []
    for event in recording["events"]:
        if event.get("kind") != "gateway":
            continue
        method, _, url = str(event.get("name", "")).partition(" ")
        answer = event.get("result") or {}
        body = answer.get("body")
        out.append(
            {
                "method": method,
                "url": url,
                "status": answer.get("status"),
                "detail": body.get("detail") if isinstance(body, dict) else None,
                "error": event.get("error"),
                "ms": event.get("ms"),
            }
        )
    return out


def write(recording: dict[str, Any], out: Path | str) -> dict[str, int]:
    """Write the four files into `out`; how many lines each got."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pairs = expansions(recording)
    files = {
        "callees.jsonl": [request for request, _ in pairs],
        "answers.jsonl": [answer for _, answer in pairs],
        "searches.jsonl": searches(recording),
        "calls.jsonl": calls(recording),
    }
    for name, lines in files.items():
        (out / name).write_text("".join(json.dumps(line) + "\n" for line in lines))
    return {name: len(lines) for name, lines in files.items()}
