"""Record one expansion per molecule, and everything upstream asked for.

usage: record_expand_one.py <gateway url> <model> <corpus file> <out dir>

Runs **inside upstream's own conda environment**, with upstream's pinned
`expand_one` source as the working directory, through

    nix run .#upstream-python-expand_one -- <this script> ...

because the thing being recorded is upstream's own process: four of
`expand_one`'s six callees are HTTP services behind the gateway, and the other
two are RDKit calls the controller makes in-process
(`canonicalize_smiles`, `rms_molecular_weight`, `number_of_rings` and the
three shape numbers). A recording made from *our* RDKit would turn a chemistry
difference into an orchestration difference and report it as the port's fault.

Two files come out, and they are two halves of one thing:

- `callees.jsonl` — one `modules/expand_one`'s `Request` per line: the
  molecule, the options, and every answer upstream's callees gave while
  expanding it. This is what the port replays.
- `upstream.json` — upstream's own `get_outcomes` return value per molecule,
  verbatim. Reshaped later by `askcos_verify.expansions.read_upstream`, where
  it can be unit-tested; nothing here interprets an answer.

**Why a patch and not a proxy.** `expand_one_controller` builds its API
clients at import time from `GATEWAY_URL` and binds them to `self` in
`__init__`, and `_price_fragment` reads the module globals directly rather
than through `self`. So the module attributes are patched, before the
controller is constructed, and that covers both kinds of user because the name
resolves at call time.

**What cannot be patched, and what is done instead.** `_get_relevance` runs in
a `multiprocessing.Pool` created in `__init__`, so the heavy-atom, ring-bond
and chiral-centre reads happen in a child process and nothing collected there
comes back. They are pure functions of the fragment in a given RDKit, so this
computes them here, in upstream's own RDKit, for every fragment upstream
priced at zero — which is exactly the set `_get_relevance` measures, since the
`if ppg:` branch returns before reading any of them. That is a weaker
recording than the other six and the page says so: it records what upstream's
RDKit answers for that string, not that upstream's child process asked.

**The options are MCTS's, not the service's.** `mcts/api/expand_one_api.py`
hardcodes `return_reacting_atoms: False`, leaves `cluster_precursors`,
`extract_template` and `selectivity_check` at false, and strips its `None`
`retro_rerank_backend` from the request so that the controller's own default
of `relevance_heuristic` applies. Four of the controller's blocks therefore
never run on a search path, and this drives the controller directly rather
than through `expand_one_server.py` so that those values are stated here
instead of being defaulted twice. See docs/equivalence/expand_one.md.
"""
import copy
import hashlib
import json
import os
import sys
import traceback

USAGE = "usage: record_expand_one.py <gateway url> <model> <corpus file> <out dir>"

# Upstream's own numbers on the search path, from `mcts/options.py`.
MAX_NUM_TEMPLATES = 100
MAX_CUM_PROB = 0.995
FILTER_THRESHOLD = 0.75
RERANK = "relevance_heuristic"
BACKEND = "template_relevance"


def retro_key(backend, model_name, max_num_templates, max_cum_prob):
    """The recording key for one retro backend option.

    Spelled to match `modules/expand_one`'s `recorded::retro_key`, which
    formats a Rust `f64` — so an integral value prints without its `.0`, and
    `0.995` prints as `0.995` in both languages. Written out rather than
    serialised, so that neither side needs the other's serialiser; the cost is
    this function, and the alternative was a key that silently stopped
    matching for one value in a hundred.
    """
    prob = float(max_cum_prob)
    spelled = str(int(prob)) if prob == int(prob) else repr(prob)
    return "%s|%s|%d|%s" % (backend, model_name, int(max_num_templates), spelled)


def shape_of(smiles, Chem):
    """`_get_relevance`'s three structural numbers, or None if RDKit cannot read.

    The arithmetic is upstream's, booleans and all: `IsInRing() -
    GetIsAromatic()` makes an aromatic ring bond contribute zero, so this is
    "non-aromatic ring bonds" and benzene scores zero for it.

    `None` is a real answer and not a hole: upstream raises on it
    (`mol.GetNumHeavyAtoms()` on `None`), and the port scores the fragment as
    zero-shaped instead, which is a divergence recorded on the component's
    page. Either way the arms have to be given the same input.
    """
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    return {
        "heavy_atoms": int(mol.GetNumHeavyAtoms()),
        "nonaromatic_ring_bonds": int(
            sum(b.IsInRing() - b.GetIsAromatic() for b in mol.GetBonds())
        ),
        "chiral_centers": len(Chem.FindMolChiralCenters(mol)),
    }


class Recorder(object):
    """What upstream's callees answered while one molecule was expanded.

    One instance per molecule: `reset` before each, and the dictionaries are
    the recording. Keys are what was asked, so asking twice records once —
    which is what makes the recording replayable in an order the port chooses
    for itself.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.canonical = {}
        self.retro = {}
        self.plausibility = {}
        self.filter_answered = None
        self.scscore = {}
        self.price = {}
        self.rms_molwt = {}
        self.num_rings = {}
        self.shape = {}

    def as_json(self):
        recording = {
            "canonical": self.canonical,
            "retro": self.retro,
            "plausibility": self.plausibility,
            "scscore": self.scscore,
            "price": self.price,
            "rms_molwt": self.rms_molwt,
            "num_rings": self.num_rings,
            "shape": self.shape,
        }
        if self.filter_answered is not None:
            recording["filter_answered"] = self.filter_answered
        return recording


def patch(controller_module, recorder, Chem):
    """Replace every callee with one that answers the same and writes it down.

    Returns nothing: the module is changed in place, and the controller must be
    constructed *after* this runs, because `__init__` binds four of these to
    `self`.
    """
    m = controller_module

    original_canonicalize = m.canonicalize_smiles
    original_retro = m.retro_controller
    original_filter = m.fast_filter_batch
    original_scscore = m.scscorer_batch
    original_pricer = m.pricer
    original_rms = m.rms_molecular_weight
    original_rings = m.number_of_rings

    def canonicalize(smi):
        # Upstream has no guard here: `MolFromSmiles` returning None makes
        # `molecule.GetAtoms()` raise AttributeError, which ends the whole
        # expansion three layers up. Recorded as a null — a real answer, which
        # the port reads as "drop this precursor" — and then re-raised, so the
        # upstream arm shows what upstream actually did.
        try:
            answer = original_canonicalize(smi)
        except Exception:
            recorder.canonical[smi] = None
            raise
        recorder.canonical[smi] = answer
        return answer

    def retro(**kwargs):
        answer = original_retro(**kwargs)
        key = retro_key(
            kwargs["backend"],
            kwargs["model_name"],
            kwargs["max_num_templates"],
            kwargs["max_cum_prob"],
        )
        if answer is None:
            # A backend that did not answer. Upstream skips it with a message
            # and narrows the expansion rather than ending it.
            recorder.retro[key] = None
            return answer
        # Copied at capture: the controller mutates these dicts in place, pops
        # `outcome` during dedup and moves `template` into `source`, so reading
        # them afterwards would record a shape nothing was ever answered in.
        results = copy.deepcopy(answer[0]) if answer else []
        recorder.retro[key] = [
            {
                "outcome": result["outcome"],
                "model_score": float(result["model_score"]),
                "normalized_model_score": float(result["normalized_model_score"]),
                # Deliberately null. The rerank reads
                # `result["template"]["necessary_reagent"]`, but the loop above
                # it has already popped `template` into `source`, and the
                # lookup sits in a bare `except (KeyError, TypeError)` — so the
                # term is dead on every search path. Recording the template's
                # real value would hand the port a number upstream never used.
                "template_necessary_reagent": None,
            }
            for result in results
        ]
        return answer

    def fast_filter(**kwargs):
        reactions = kwargs["rxn_smiles"]
        answer = original_filter(**kwargs)
        scores = list(answer or [])
        if len(scores) == len(reactions):
            for reaction, score in zip(reactions, scores):
                recorder.plausibility[reaction] = float(score)
        else:
            # An empty answer (upstream substitutes 0.5 for every reaction and
            # the node looks like a dead end) or a short one (upstream's `zip`
            # silently drops the tail as though it had been judged
            # implausible). Neither is expressible as a map from reaction to
            # score, so the answer is kept verbatim and replayed as given.
            recorder.filter_answered = [float(score) for score in scores]
        return answer

    def scscore(**kwargs):
        answer = original_scscore(**kwargs)
        for smiles, score in (answer or {}).items():
            recorder.scscore[smiles] = float(score)
        return answer

    def price(smiles, canonicalize=False, **kwargs):
        ppg = original_pricer(smiles=smiles, canonicalize=canonicalize, **kwargs)
        recorder.price[smiles] = {
            "ppg": float(ppg),
            # Always empty on the search path: `_price_fragment`'s non-SMARTS
            # branch sets `source = ""`, and only an abstracted-group model
            # name takes the other branch.
            "source": "",
            # Upstream cannot tell a catalogue miss from a pricer that is
            # down — both are 0.0 — so neither can this. The flag exists for a
            # recorder that can; saying `false` here would be a claim.
            "substituted": False,
        }
        return ppg

    def smarts_price(*args, **kwargs):
        raise RuntimeError(
            "the SMARTS pricer was asked for a price, so this is the "
            "abstracted-group path (HIGHER_LEVEL_MODEL_NAMES) and not the one "
            "the port models: use a model name that is not higher-level"
        )

    def rms_molwt(smiles):
        answer = original_rms(smiles)
        recorder.rms_molwt[smiles] = float(answer)
        return answer

    def num_rings(smiles):
        answer = original_rings(smiles)
        recorder.num_rings[smiles] = int(answer)
        return answer

    m.canonicalize_smiles = canonicalize
    m.retro_controller = retro
    m.fast_filter_batch = fast_filter
    m.scscorer_batch = scscore
    m.pricer = price
    m.pricer_smarts = smarts_price
    m.rms_molecular_weight = rms_molwt
    m.number_of_rings = num_rings


def main(argv):
    if len(argv) != 4:
        print(USAGE, file=sys.stderr)
        return 2
    gateway, model, corpus_path, out_dir = argv

    # Before the import: the module builds its clients at import time from
    # this, defaulting to http://0.0.0.0:9100.
    os.environ["GATEWAY_URL"] = gateway

    from rdkit import Chem

    # The launcher leaves the module's pinned source as the working directory,
    # but a script's own directory is what lands on `sys.path` — so without
    # this the import fails with `No module named 'expand_one_controller'`
    # after the stack has already come up. `upstream_inputs.py` does the same
    # thing for the same reason.
    sys.path.insert(0, os.getcwd())
    import expand_one_controller as controller

    molecules = [
        line.strip()
        for line in open(corpus_path)
        if line.strip() and not line.startswith("#")
    ]

    recorder = Recorder()
    patch(controller, recorder, Chem)
    # After the patch, not before: `__init__` binds the module globals to
    # `self`, so a controller built first would hold the real clients.
    expander = controller.ExpandOneController()

    options = {
        "retro_backend": BACKEND,
        "retro_model_name": model,
        "max_num_templates": MAX_NUM_TEMPLATES,
        "max_cum_prob": MAX_CUM_PROB,
        "use_fast_filter": True,
        "filter_threshold": FILTER_THRESHOLD,
        "rerank": RERANK,
        "banned_chemicals": [],
        "banned_reactions": [],
    }
    port_options = {
        "backends": [
            {
                "retro_backend": BACKEND,
                "retro_model_name": model,
                "max_num_templates": MAX_NUM_TEMPLATES,
                "max_cum_prob": MAX_CUM_PROB,
            }
        ],
        "banned_chemicals": [],
        "banned_reactions": [],
        "use_fast_filter": True,
        "filter_threshold": FILTER_THRESHOLD,
        "rerank": RERANK,
    }

    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    requests_path = os.path.join(out_dir, "callees.jsonl")
    upstream_path = os.path.join(out_dir, "upstream.json")

    cases, skipped = [], []
    with open(requests_path, "w") as requests_file:
        for smiles in molecules:
            # Upstream canonicalises the product twice under one name:
            # `canonicalize_smiles`, which clears atom-map numbers, and then
            # `Chem.MolToSmiles(mol, isomericSmiles=True)`, which does not. The
            # second decides the self-reaction test and one of the two banned
            # spellings. The port models a single form, so a molecule whose two
            # forms differ — one carrying atom maps — is outside what it claims
            # and is left out here rather than compared and refuted.
            mol = Chem.MolFromSmiles(smiles)
            if mol is None:
                skipped.append({"smiles": smiles, "why": "upstream's RDKit cannot read it"})
                continue
            cleared = controller.canonicalize_smiles(smiles)
            kept = Chem.MolToSmiles(mol, isomericSmiles=True)
            if cleared != kept:
                skipped.append(
                    {
                        "smiles": smiles,
                        "why": (
                            "upstream's two canonical forms differ (%r with atom maps cleared, "
                            "%r without); the port models one form, so this molecule is "
                            "outside its claim" % (cleared, kept)
                        ),
                    }
                )
                continue

            recorder.reset()
            case = {"smiles": smiles}
            try:
                result = expander.get_outcomes(
                    smiles=smiles,
                    retro_backend_options=[
                        controller.RetroBackendOption(
                            retro_backend=BACKEND,
                            retro_model_name=model,
                            max_num_templates=MAX_NUM_TEMPLATES,
                            max_cum_prob=MAX_CUM_PROB,
                        )
                    ],
                    banned_chemicals=[],
                    banned_reactions=[],
                    use_fast_filter=True,
                    fast_filter_threshold=FILTER_THRESHOLD,
                    retro_rerank_backend=RERANK,
                    cluster_precursors=False,
                    extract_template=False,
                    return_reacting_atoms=False,
                    selectivity_check=False,
                )
                case["result"] = result
            except Exception:
                # Upstream's own failure, kept as the answer it is: the service
                # turns this into `status: FAIL`, `ExpandOneAPI` turns that into
                # `None`, and MCTS reads it as a chemical with no precursors.
                # Three layers, one dead end — and a recording that said
                # nothing here would make it look like a molecule the corpus
                # never had.
                case["error"] = traceback.format_exc(limit=3).strip().splitlines()[-1]

            # The shape numbers, computed here because upstream's are read in a
            # pool child. Only for fragments priced at zero, which is exactly
            # the set `_get_relevance` measures.
            for fragment, priced in recorder.price.items():
                if not priced["ppg"]:
                    recorder.shape[fragment] = shape_of(fragment, Chem)

            requests_file.write(
                json.dumps(
                    {
                        "smiles": smiles,
                        "options": port_options,
                        "recording": recorder.as_json(),
                    },
                    sort_keys=True,
                )
                + "\n"
            )
            cases.append(case)
            kept_outcomes = len(case.get("result") or [])
            print(
                "%s: %d outcome(s)%s"
                % (smiles, kept_outcomes, ", FAILED" if "error" in case else ""),
                file=sys.stderr,
            )

    digest = hashlib.sha256(open(requests_path, "rb").read()).hexdigest()[:16]
    with open(upstream_path, "w") as f:
        json.dump(
            {
                "gateway": gateway,
                "options": options,
                # The recording both arms are driven by, named by its contents:
                # two arms replaying different answers are not two readings of
                # one thing, and this is the only fingerprint those megabytes
                # have.
                "callees": digest,
                "requests": requests_path,
                "skipped": skipped,
                "cases": cases,
            },
            f,
            indent=1,
            # Upstream's results arrive as JSON over HTTP, so this should never
            # fire; `default` is here so that a value which somehow is not
            # JSON — a Mongo `ObjectId` carried in a template, say — costs a
            # readable string in one field rather than the whole recording.
            default=str,
        )
    print(
        "recorded %d expansion(s) (%d skipped) -> %s, %s (callees %s)"
        % (len(cases), len(skipped), requests_path, upstream_path, digest),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
