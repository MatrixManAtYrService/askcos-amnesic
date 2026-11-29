"""A fixed expander: upstream's one-step model, replaced by a table.

Upstream's tree search asks the gateway for expansions, and the gateway asks
whatever `tree_search_expand_one`'s `custom_prediction_url` names. Point that
at this and the search still runs — it just gets its precursors from a table
instead of from a neural model behind TorchServe.

Two reasons the comparison wants that, both about what a difference would
*mean* rather than about saving time:

- A search driven by the real expander compares two models as well as two
  searches. If the trees differ, nothing says which half moved. With the same
  table on both sides, a difference is the search's.
- The real expander is the expensive half: a conda environment, a JVM, and the
  weights. Replacing it is what lets this run beside another project's VMs on
  one box.

**What this does not fake.** Everything the comparison is actually about:
MCTS's selection, its tree, its termination and its path enumeration are
upstream's own code, unmodified, running in upstream's own environment. The
fake is one HTTP endpoint at the edge, and `nix/upstream/` is not patched to
install it — the gateway's config already has the override.

The table is chemistry only in shape. The molecules are real and rdkit can
parse them (MCTS canonicalizes everything it is handed, and silently drops
what it cannot read), but the scores are made up and the routes are not a
claim about how anything is really made. A table that produced interesting
chemistry would be a worse instrument: what is wanted is a branching factor
and a depth that a person can check by eye.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PATH = "/get_outcomes"

# What the table is for: a tree with a branch that rejoins (two routes to
# phenol), one dead end (benzene expands to nothing), and a depth of three, so
# an iteration bound of a handful already explores all of it. Scores descend
# so that MCTS has a reason to prefer one branch, and the preference is
# visible in the order it expands.
TABLE: dict[str, list[list[str]]] = {
    # aspirin -> acetic acid + salicylic acid, or anhydride + salicylic acid
    "CC(=O)Oc1ccccc1C(=O)O": [
        ["CC(=O)O", "O=C(O)c1ccccc1O"],
        ["CC(=O)OC(C)=O", "O=C(O)c1ccccc1O"],
    ],
    # salicylic acid -> phenol (Kolbe-Schmitt, loosely)
    "O=C(O)c1ccccc1O": [["Oc1ccccc1", "O=C=O"]],
    # phenol -> benzene, or chlorobenzene
    "Oc1ccccc1": [["c1ccccc1"], ["Clc1ccccc1"]],
    # benzene and the rest expand to nothing: the table's leaves
    "c1ccccc1": [],
}

SCORES = (0.9, 0.45, 0.2, 0.1)  # by rank, so a rank's score never depends on the molecule


def leaves(table: dict[str, list[list[str]]] | None = None) -> tuple[str, ...]:
    """The table's leaves: precursors it cannot expand further.

    Computed rather than written down, because writing it down is how run 26
    came to enumerate no routes at all. A `custom_buyables` list naming three
    of these five left acetic acid and acetic anhydride non-terminal and
    unexpandable — dead ends — so every route through them was dropped, and
    the `routes` claim compared two empty lists and confirmed. An input that
    has to agree with the table is one the table should produce.
    """
    table = TABLE if table is None else table
    reachable = {p for routes in table.values() for route in routes for p in route}
    return tuple(sorted(p for p in reachable if not table.get(p)))


@dataclasses.dataclass(frozen=True)
class Call:
    """One expansion the search asked for, in the order it asked."""

    smiles: str
    results: int


def outcomes(smiles: str, table: dict[str, list[list[str]]] | None = None) -> list[dict[str, Any]]:
    """Upstream's `RetroResult` list for `smiles`: [] for anything not in the table.

    The shape is `wrappers/tree_search/expand_one.py`'s, which the gateway
    parses into its own models — a field short of it and the gateway raises
    rather than passing a half-filled answer to the search.
    """
    table = TABLE if table is None else table
    out = []
    for rank, precursors in enumerate(table.get(smiles, []), start=1):
        joined = ".".join(precursors)
        score = SCORES[min(rank, len(SCORES)) - 1]
        out.append(
            {
                "outcome": joined,
                "average_model_score": score,
                "precursor_score": score,
                "precursor_rank": rank,
                "precursor_properties": {},
                "model_metadata": [
                    {
                        "direction": "retro",
                        "backend": "fixed_expander",
                        "model_name": "fixed_expander",
                        "attributes": {},
                        "model_score": score,
                        "normalized_model_score": score,
                        "rank": rank,
                        "source": {"table": "askcos_verify.expander"},
                    }
                ],
                "reaction_properties": {
                    # MCTS keys its reaction nodes on this string, so it has to
                    # be the one the precursors and the product spell out.
                    "canonical_reaction_smiles": f"{joined}>>{smiles}",
                    "mapped_smiles": None,
                    # Fixed, not 1.0: a plausibility of exactly one would hide a
                    # comparison that dropped the field altogether.
                    "plausibility": 0.8,
                    "reacting_atoms": [],
                },
            }
        )
    return out


class _Handler(BaseHTTPRequestHandler):
    table: dict[str, list[list[str]]] = TABLE
    calls: list[Call] = []
    lock = threading.Lock()

    def do_POST(self) -> None:  # noqa: N802 (http.server's spelling)
        if self.path.rstrip("/") != PATH:
            self._json(404, {"detail": "Not Found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            self._json(422, {"status": "FAIL", "error": f"not JSON: {exc}", "results": []})
            return
        smiles = request.get("smiles", "")
        results = outcomes(smiles, self.table)
        with self.lock:
            self.calls.append(Call(smiles, len(results)))
        self._json(200, {"status": "SUCCESS", "error": "", "results": results})

    def do_GET(self) -> None:  # noqa: N802
        # The gateway's readiness probe GETs the prediction URL and counts
        # anything but a 404 as up (`wrappers/base.py`), which is how a
        # FastAPI module answers a GET on a POST-only route.
        self._json(405, {"detail": "Method Not Allowed"})

    def _json(self, status: int, body: dict[str, Any]) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args: Any) -> None:
        return  # one line per expansion is noise; `calls` is the record


class FixedExpander:
    """The table, served on a port of its own, with what it was asked kept.

    `calls` is the point of keeping anything: a run that never reached the
    expander (a cached answer, a search that gave up at the root) looks exactly
    like a successful one in the tree, and the call list is what tells them
    apart.
    """

    def __init__(self, port: int, table: dict[str, list[list[str]]] | None = None):
        self.table = TABLE if table is None else table
        handler = type("_Bound", (_Handler,), {"table": self.table, "calls": [], "lock": threading.Lock()})
        self.handler = handler
        self.server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{PATH}"

    @property
    def calls(self) -> list[Call]:
        return list(self.handler.calls)  # type: ignore[attr-defined]

    def forget(self) -> None:
        self.handler.calls.clear()  # type: ignore[attr-defined]

    def __enter__(self) -> FixedExpander:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def main(argv: list[str] | None = None) -> int:
    """Serve the table until interrupted: `python -m askcos_verify.expander`.

    For a person poking at a standing stack by hand, which is how the first
    one of these was debugged — the gateway rejected the search's default
    model name before ever calling the expander, and finding that out needed
    one request against a stack with the table already listening.
    """
    import argparse
    import signal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9399, help="where to listen (0: any free port)")
    args = parser.parse_args(argv)
    with FixedExpander(port=args.port) as fake:
        print(f"the table is at {fake.url} ({len(fake.table)} molecules)", flush=True)
        signal.pause()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
