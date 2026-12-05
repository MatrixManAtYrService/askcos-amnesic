"""Smoke test for the native upstream stack: one request per service.

Leaf services are called directly with the sample queries from their READMEs.
expand-one and MCTS are called through the gateway, as upstream's own tests do.
Exit status is the number of failed checks.
"""
import json
import sys
import time
import urllib.error
import urllib.request

MODEL = "bkms_metabolic"
ASPIRIN = "CC(=O)Oc1ccccc1C(=O)O"


def call(url, body=None, timeout=120):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def template_relevance():
    out = call(f"http://127.0.0.1:9410/predictions/{MODEL}", {"smiles": [ASPIRIN]})
    reactants = out[0]["reactants"]
    assert reactants, "no precursors returned"
    return f"{len(reactants)} precursors, top: {reactants[0]}"


def fast_filter():
    out = call(
        "http://127.0.0.1:9611/filter_with_threshold",
        {"smiles": ["CCO.CC(=O)O", "CCOC(=O)C"], "threshold": 0.75},
    )
    assert out["status"] == "SUCCESS", out["error"]
    score = out["results"][0]["score"]
    # Upstream's README documents 0.9789425730705261 for this query.
    assert abs(score - 0.9789425730705261) < 1e-4, f"score {score}"
    return f"score {score}"


def scscore():
    out = call("http://127.0.0.1:9741/scscore", {"smiles": "CCCOCCC"})
    assert out["status"] == "SUCCESS", out["error"]
    return f"score {out['results']}"


def rxnmapper():
    out = call(
        "http://127.0.0.1:9671/ibm_rxnmapper",
        {"smiles": ["CC(C)S.CN(C)C=O.Fc1cccnc1F.O=C([O-])[O-].[K+].[K+]>>CC(C)Sc1ncccc1F"]},
    )
    assert out["status"] == "SUCCESS", out["error"]
    return str(out["results"][0])[:100]


def gateway_status():
    out = call("http://127.0.0.1:9100/api/admin/get-backend-status")
    started = [m for m in out["modules"] if m["to_start"]]
    not_ready = [m["name"] for m in started if not m["ready"]]
    assert not not_ready, f"not ready: {not_ready}"
    return f"{len(started)} modules ready"


def expand_one():
    out = call(
        "http://127.0.0.1:9100/api/tree-search/expand-one/call-sync-without-token",
        {
            "smiles": ASPIRIN,
            "retro_backend_options": [
                {"retro_backend": "template_relevance", "retro_model_name": MODEL}
            ],
            "cluster_precursors": False,
        },
        timeout=300,
    )
    assert out["status_code"] == 200, out["message"]
    results = out["result"]
    assert results, "no outcomes"
    return f"{len(results)} outcomes, top: {results[0]['outcome']}"


def mcts():
    # The pricer needs seeded buyables to terminate a route, so with an empty
    # Mongo this checks only that a search runs and returns a well-formed result.
    out = call(
        "http://127.0.0.1:9311/get_buyable_paths",
        {
            "smiles": "CC(=O)Nc1ccc(O)cc1",
            "expand_one_options": {
                "retro_backend_options": [
                    {"retro_backend": "template_relevance", "retro_model_name": MODEL}
                ]
            },
            "build_tree_options": {"expansion_time": 15, "max_iterations": 20},
        },
        timeout=300,
    )
    assert out["status"] == "SUCCESS", out["error"]
    stats = out["results"].get("stats", {})
    return f"stats {json.dumps(stats)[:160]}"


CHECKS = [
    template_relevance, fast_filter, scscore, rxnmapper, gateway_status, expand_one, mcts,
]


def main():
    wanted = set(sys.argv[1:])
    failures = 0
    for check in CHECKS:
        if wanted and check.__name__ not in wanted:
            continue
        started = time.time()
        try:
            detail = check()
            verdict = "ok  "
        except urllib.error.HTTPError as error:
            failures += 1
            verdict = "FAIL"
            detail = f"HTTP {error.code}: {error.read().decode(errors='replace')[:400]}"
        except Exception as error:  # noqa: BLE001 - report every failure kind
            failures += 1
            verdict = "FAIL"
            detail = f"{type(error).__name__}: {error}"
        print(f"{verdict} {check.__name__:20s} {time.time() - started:6.1f}s  {detail}")
    return failures


if __name__ == "__main__":
    sys.exit(main())
