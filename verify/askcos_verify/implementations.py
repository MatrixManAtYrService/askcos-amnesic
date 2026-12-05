"""One search, behind one interface, however it is implemented.

The comparison this repository exists for is "upstream's tree search and the
ported one, given the same inputs, give the same outputs". Until today both
arms of `tree_search_matches` reached upstream through the same lines of code,
called twice. That answers "is the search reproducible" and leaves the harness
itself unexamined: every lens, every refusal and every key is exercised only
in the one configuration where both sides are identical by construction.

So the search is behind a protocol, and the comparison takes two of them. The
question that becomes askable is **is an implementation equivalent to
itself, through the cross-implementation path?** — structurally the comparison
we are after, with an answer that is known in advance. A `no` is a harness bug
by construction, which is the only kind of bug a self-comparison can find and
precisely the kind this harness keeps producing: two node fields that were
constants, a `routes` claim comparing two empty lists, a Mongo that remembered
a catalogue nobody asked for.

Three implementations are worth having:

- `Live` is upstream, reached over HTTP. It needs the fermenter.
- `Replay` answers from a recording made earlier. It is the stand-in for the
  WASM implementation that does not exist yet, and it needs nothing — so the
  self-equivalence suite runs in milliseconds, locally, in `pytest`.
- the ported search, when phase 5 lands, which is why `name` is data rather
  than a class.

**`Replay` is deliberately strict.** It refuses to answer a question its
recording was not made for: another target, or different options. A mock that
answered anything would hide the one mistake this layer is meant to make
impossible — comparing two arms that were asked different things — and that
mistake is not hypothetical, since `judge_trees` had no input guard at all
until this afternoon.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any, Protocol

from askcos_verify import trees


class Mismatch(RuntimeError):
    """An implementation was asked something it cannot honestly answer."""


class Searcher(Protocol):
    """Whatever can run one tree search and record it."""

    name: str

    def search(self, target: str, options: trees.Options) -> trees.Recording: ...


@dataclasses.dataclass(frozen=True)
class Live:
    """Upstream's MCTS, over HTTP, through the gateway.

    `ask` is the request function and `build` turns an answer into a
    recording, both injected: this class is then the only thing that knows the
    shape of the exchange, and nothing about HTTP is in the way of testing the
    layer.
    """

    ask: Any  # (target, options) -> the gateway's payload
    build: Any  # (payload, arm, target, options) -> Recording
    name: str = "upstream"

    def search(self, target: str, options: trees.Options) -> trees.Recording:
        answered = self.ask(target, options)
        return self.build(answered, self.name, target, options)


@dataclasses.dataclass(frozen=True)
class Replay:
    """An implementation that answers from a recording made earlier.

    The stand-in for a port that does not exist yet, and the cheap half of the
    self-equivalence suite. Two properties make it worth trusting:

    - **the answer is rebuilt, not handed back.** The recording is serialised
      and parsed again on every call, so two `Replay`s never share an object
      and a lens cannot agree because it was shown the same thing twice. That
      is not pedantry: a comparison that passes two references to one object
      confirms whatever it is asked.
    - **it refuses what it cannot answer** (see the module docstring).
    """

    recording: trees.Recording
    name: str = "replay"

    @classmethod
    def from_file(cls, path: Path | str, name: str = "replay") -> Replay:
        raw = json.loads(Path(path).read_text())
        return cls(trees.Recording.model_validate(raw), name)

    def search(self, target: str, options: trees.Options) -> trees.Recording:
        if self.recording.target != target:
            raise Mismatch(
                f"{self.name} holds a search for {self.recording.target!r}, "
                f"and was asked for {target!r}"
            )
        differing = trees.options_differ(self.recording.options, options)
        if differing:
            raise Mismatch(
                f"{self.name} holds a search made with other inputs (" + "; ".join(differing) + ")"
            )
        fresh = trees.Recording.model_validate(json.loads(self.recording.model_dump_json()))
        return fresh.model_copy(update={"arm": self.name})


def perturbed(recording: trees.Recording, name: str = "perturbed") -> Replay:
    """A `Replay` whose graph has one edge moved: the negative control.

    Here rather than in the experiment because it is part of what makes a
    self-comparison meaningful. "Equivalent to itself" is only evidence if the
    same machinery can also say "not equivalent"; without this, a comparison
    that confirmed everything would pass the suite.
    """
    edges = [list(edge) for edge in recording.edges]
    if not edges:
        raise Mismatch("the recording has no edges to perturb")
    edges[0] = [edges[0][0], "CCO"]  # a step the search did not take
    moved = recording.model_copy(update={"edges": [tuple(e) for e in edges], "arm": name})
    return Replay(moved, name)
