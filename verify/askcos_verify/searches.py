"""The ported tree search as an arm of the comparison.

Two things live here: the request the port is handed, and the implementation
that runs it.

**Where the recording comes from, and why there is no recorder in upstream's
process.** The expansion comparison one level down needs a recorder inside
upstream's own Python (`nix/golden/record_expand_one.py`), because the numbers
it compares — plausibilities, scscores, prices per fragment — are answers
upstream swallows into a reshaped result and never reports. The tree search is
different: *everything its callees told it is in the answer it gives back.*

- the expansions, because the table served them and
  `expander.Call.answered` keeps each list verbatim, jitter included;
- the price of every chemical, because `purchase_price` is a node attribute
  and survives upstream's own serialisation;
- the history of every chemical, likewise `as_reactant` and `as_product`;
- canonicalisation, which is checked rather than assumed — see
  [`canonical_identity`].

So the recording is assembled from upstream's own answer and the table's own
answers, and every number in it is upstream's. That is one fewer conda
environment, one fewer stack stage, and — the part that matters — one fewer
place where two implementations could be handed different inputs.

**What the port is not given.** `scscore` is absent because nothing asks for
it: the only reader is the `max_scscore` termination criterion, which is off
on the default path (`termination_logic` is `{"and": ["buyable"]}`). A request
that switched it on would come back `incomplete`, naming the molecule, which
is the right answer to a recording that does not cover the question.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path
from typing import Any

from askcos_verify import trees

#: Upstream's own defaults for the knobs `trees.Options` does not carry, which
#: the experiment never changes. Written down once here rather than spread
#: through the request: a port handed a different default would be compared
#: under different inputs, and `trees.inputs_differ` cannot see these.
UPSTREAM_DEFAULTS: dict[str, Any] = {
    "exploration_weight": 1.0,
    "return_first": False,
    "max_trees": 500,
    "max_paths": 200,
    "termination_logic": {"and": ["buyable"]},
    "sorting_metric": "plausibility",
    "validate_paths": True,
}


class Short(RuntimeError):
    """The port could not be given what it needs, or answered that it was not."""


def expansions_from(calls: list[Any]) -> dict[str, list[dict[str, Any]]]:
    """What the table answered, by the molecule it was asked about.

    A molecule asked about twice is recorded once: the table is a pure
    function of the question (`expander.outcomes` keys its jitter on the
    molecule and the rank), so two answers to one question are the same
    answer. If they ever were not, this would be the place that noticed —
    hence the check rather than a silent overwrite.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        answered = [dict(result) for result in getattr(call, "answered", ())]
        held = out.get(call.smiles)
        if held is not None and held != answered:
            raise Short(
                f"the table answered {call.smiles!r} two different ways, so no single "
                f"recording of it can be replayed"
            )
        out[call.smiles] = answered
    return out


def canonical_identity(
    expansions: dict[str, list[dict[str, Any]]], nodes: list[trees.Node]
) -> dict[str, str]:
    """The canonical form of everything the port will canonicalise.

    Upstream canonicalises the target and every outcome with its own RDKit,
    and this recording has to carry those answers. They are not in the
    response — `precursor_smiles` is one of the attributes upstream strips —
    so they are **derived, and the derivation is checked**:

    every chemical node in upstream's tree was created by splitting a
    canonical outcome, so if every fragment of every outcome appears verbatim
    as a chemical node, then upstream's canonicalisation was the identity on
    those strings. That is a proof over this table rather than an assumption
    about SMILES, and a table whose strings are not canonical fails it here —
    before anything is compared — instead of producing a tree that differs for
    a reason nobody wrote down.
    """
    chemicals = {node.smiles for node in nodes if ">>" not in node.smiles}
    out: dict[str, str] = {}
    for smiles, results in expansions.items():
        out[smiles] = smiles
        for result in results:
            outcome = result.get("outcome", "")
            if not outcome:
                continue
            missing = [
                fragment for fragment in outcome.split(".") if fragment not in chemicals
            ]
            if missing:
                raise Short(
                    f"the outcome {outcome!r} has fragments upstream's tree does not "
                    f"hold as chemicals ({', '.join(repr(m) for m in missing)}), so "
                    f"upstream's canonicalisation was not the identity on it and this "
                    f"recording cannot say what it was"
                )
            out[outcome] = outcome
            for fragment in outcome.split("."):
                out[fragment] = fragment
    return out


def request_from(
    recording: trees.Recording,
    calls: list[Any],
    *,
    node_prices: dict[str, float],
    node_history: dict[str, dict[str, int]],
) -> dict[str, Any]:
    """The port's `Request`, built from upstream's own answer.

    `node_prices` and `node_history` come from the response's `node_dict`,
    which is where upstream reports what the pricer and the historian told it.
    They are passed in rather than read off `recording` because
    `trees.Recording` keeps the price and drops the history: the lens compares
    prices and has no use for popularity, and widening the recording to carry
    an input nothing claims would be the mistake that `Node`'s docstring
    describes.
    """
    expansions = expansions_from(calls)
    canonical = canonical_identity(expansions, recording.nodes)
    chemicals = sorted(
        {node.smiles for node in recording.nodes if ">>" not in node.smiles}
        | set(canonical)
        | {recording.target}
    )
    price = {}
    history = {}
    for smiles in chemicals:
        if ">>" in smiles or "." in smiles:
            # A joined outcome is canonicalised but never priced: upstream
            # prices the fragments.
            continue
        price[smiles] = {"ppg": node_prices.get(smiles, 0.0), "properties": None}
        seen = node_history.get(smiles, {})
        history[smiles] = {
            "as_reactant": int(seen.get("as_reactant", 0)),
            "as_product": int(seen.get("as_product", 0)),
        }
    options = recording.options
    return {
        "target": recording.target,
        "options": {
            "max_iterations": options.max_iterations,
            "max_depth": options.max_depth,
            "max_branching": options.max_branching,
            "custom_buyables": list(options.custom_buyables),
            **UPSTREAM_DEFAULTS,
        },
        "recording": {
            "expansions": expansions,
            "canonical": canonical,
            "price": price,
            "historian": history,
            "scscore": {},
        },
    }


def prices_and_history(result: dict[str, Any]) -> tuple[dict[str, float], dict[str, dict[str, int]]]:
    """What the pricer and the historian told upstream, off its own answer."""
    nodes = result["uds"]["node_dict"]
    prices: dict[str, float] = {}
    history: dict[str, dict[str, int]] = {}
    for smiles, node in nodes.items():
        if ">>" in smiles:
            continue
        price = node.get("purchase_price", node.get("ppg"))
        prices[smiles] = 0.0 if price is None else float(price)
        history[smiles] = {
            "as_reactant": int(node.get("as_reactant") or 0),
            "as_product": int(node.get("as_product") or 0),
        }
    return prices, history


@dataclasses.dataclass(frozen=True)
class Ported:
    """The ported search, replayed over the recording, through `nix run`.

    The runner is `nix run .#mcts-run -- <searches.jsonl> <answers.jsonl>`:
    one JSON request per line in, one answer per line out, no weights and no
    chemistry module, because everything the search would have asked for is in
    the request.

    `request` is built once, by the caller, from upstream's answer — so this
    class only runs it. That split is on purpose: the request is the half that
    decides whether the two arms were asked the same thing, and it is worth
    being testable without a nix store.
    """

    request: dict[str, Any]
    work: Path
    repo: Path
    name: str = "port"
    #: Where the request and the answer are kept, for a person reading a run.
    label: str = "mcts"

    def search(self, target: str, options: trees.Options) -> trees.Recording:
        if self.request["target"] != target:
            raise Short(
                f"the request is for {self.request['target']!r} and the comparison "
                f"asked for {target!r}"
            )
        answered = self.answer()
        if answered.get("outcome") == "incomplete":
            raise Short(
                "the recording did not cover what the port asked for: "
                + ", ".join(answered.get("missing", []))
            )
        if answered.get("outcome") != "searched":
            raise Short(
                f"the port refused the search: {answered.get('why', answered.get('outcome'))}"
            )
        payload = answered["payload"]
        return trees.from_response(
            payload,
            arm=self.name,
            target=target,
            options=options,
            expansions=list(answered.get("asked", [])),
        )

    def answer(self) -> dict[str, Any]:
        """Run the port once and read its one answer."""
        self.work.mkdir(parents=True, exist_ok=True)
        requests = self.work / f"{self.label}.request.jsonl"
        answers = self.work / f"{self.label}.answer.jsonl"
        requests.write_text(json.dumps(self.request) + "\n")
        run = subprocess.run(  # noqa: S603 (a nix app, with paths we built)
            ["nix", "run", f"{self.repo}#mcts-run", "--", str(requests), str(answers)],
            capture_output=True,
            text=True,
            timeout=3600,
            check=False,
            cwd=self.repo,
        )
        if run.returncode != 0:
            raise Short(
                f"the port's runner failed ({run.returncode}): {run.stderr[-800:]}"
            )
        lines = [line for line in answers.read_text().splitlines() if line.strip()]
        if len(lines) != 1:
            raise Short(f"expected one answer from the port, got {len(lines)}")
        return json.loads(lines[0])
