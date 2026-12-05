"""Record what the Retro* planner's own two RDKit functions answer.

usage: record_rings.py <gateway url> <molecules file> <out file>

Runs **inside upstream's own conda environment**, with upstream's pinned
`retro_star` source as the working directory, through

    nix run .#upstream-python-retro_star -- <this script> ...

Two functions, and they are the two the planner calls in its own process
rather than over HTTP:

- `number_of_rings`, which is upstream's **default value function**
  (`use_value_network` is `False` in `BuildTreeOptions`). Every chemical the
  planner creates gets one, terminal chemicals included, and it initialises
  that chemical's reaction number — so it is an input to every cost in the
  tree and to every decision about what to expand next.
- `canonicalize_smiles`, which has **no guard** in this planner: it is
  `Chem.MolToSmiles(Chem.MolFromSmiles(smiles), isomericSmiles=True)`, so an
  unreadable SMILES raises rather than being skipped. Recording `null` for
  one lets the port refuse the search the way upstream would fail it, instead
  of quietly exploring a tree upstream never reaches.

**Why this exists when the MCTS flow needs no recorder.** That comparison gets
everything from upstream's own answer: the expansions come from the table,
and the prices and history counts are node attributes that survive upstream's
serialisation. `Vm` does not — `get_graph_from_tree` strips every attribute
outside `PATH_KEY_DICT` — so the ring counts are the one input to this
planner that cannot be read back out of what it answered. Computing them with
*our* RDKit would turn a chemistry difference into a planner difference and
report it as the port's fault.

**Imported from the planner's own module, not from RDKit.** The names come out
of `retro_star_controller`, so what is recorded is the function the planner
calls — including its `int()` cast and its `isomericSmiles=True` — rather than
a reimplementation that happens to agree today.
"""

import json
import os
import sys


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    gateway, molecules_path, out_path = argv[1], argv[2], argv[3]

    # The module builds its API clients at import time from this, defaulting
    # to http://0.0.0.0:9100. Nothing here calls them; it is set so that the
    # import cannot pick up a different gateway than the run is using.
    os.environ["GATEWAY_URL"] = gateway

    # A script's own directory lands on `sys.path`, not the working directory,
    # and the module's pinned source is the working directory. Run 51 cost
    # twenty-six minutes to learn that.
    sys.path.insert(0, os.getcwd())
    import retro_star_controller as controller  # noqa: PLC0415 (after the env is set)

    with open(molecules_path) as handle:
        molecules = [line.strip() for line in handle if line.strip()]

    canonical: dict[str, str | None] = {}
    rings: dict[str, int] = {}
    unreadable: list[str] = []
    for smiles in molecules:
        try:
            canonical[smiles] = controller.canonicalize_smiles(smiles)
        except Exception:  # noqa: BLE001 (upstream raises; that is the recording)
            canonical[smiles] = None
            unreadable.append(smiles)
            continue
        # Only for what canonicalised: `number_of_rings` would raise on the
        # same molecule, and for the same reason.
        try:
            rings[smiles] = controller.number_of_rings(smiles)
        except Exception:  # noqa: BLE001
            unreadable.append(smiles)

    out = {
        "canonical": canonical,
        "rings": rings,
        "unreadable": unreadable,
        # So a reader can tell which module's RDKit answered.
        "module": "tree_search_retro_star",
    }
    with open(out_path, "w") as handle:
        json.dump(out, handle, indent=1, sort_keys=True, default=str)
    print(
        f"record_rings: {len(rings)} ring counts, "
        f"{len(canonical)} canonical forms, {len(unreadable)} unreadable",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
