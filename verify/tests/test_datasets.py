"""The manifest, and the stash that makes a fermenter disposable.

No downloads here: `Stash.fetch` is the only part that reaches the network and
these tests hand it a file instead. What is actually being checked is the
bookkeeping — because the failure that would hurt is a stash that believes it
holds something it does not, which turns into a seeded fermenter full of the
wrong data rather than into an error.
"""

from __future__ import annotations

import json

import pytest

from askcos_verify import datasets


def test_every_dataset_names_a_tier_that_exists() -> None:
    for d in datasets.MANIFEST:
        assert d.tier in datasets.TIERS, d.name


def test_every_hosted_dataset_has_one_upstream_url() -> None:
    # The manifest was transcribed by hand once, and a wrong URL here would
    # fetch the wrong file under the right name — the one error the digest
    # cannot catch, because it would be recorded as that file's digest.
    hosted = [d for d in datasets.MANIFEST if d.url]
    assert len(hosted) == 20
    assert all(d.url and d.url.startswith("https://www.dropbox.com/scl/fi/") for d in hosted)
    assert len({d.url for d in hosted}) == len(hosted), "two datasets share a URL"
    assert len({d.name for d in datasets.MANIFEST}) == len(datasets.MANIFEST)


def test_the_buyables_load_in_the_order_upstream_loads_them() -> None:
    # deploy.sh drops the collection on the first file and upserts the rest,
    # so the order is part of what the resulting database is.
    buyables = [d for d in datasets.MANIFEST if d.collection == "buyables"]
    assert [d.name.split("/")[-1] for d in buyables][0] == "mcule_buyables_fd2.json.gz"
    assert all(d.mode == "upsert" for d in buyables)


def test_the_default_profile_is_what_the_comparison_needs() -> None:
    bkms = datasets.PROFILES["bkms"]
    assert any("retro.templates.bkms_metabolic" in n for n in bkms)
    # The buyables are in it because without them nothing is purchasable and a
    # tree search has to be told what to stop at.
    assert sum(1 for n in bkms if n.startswith("buyables/")) == 4
    assert all(n in datasets.BY_NAME for n in bkms)
    assert sum(datasets.BY_NAME[n].bytes for n in bkms) < 100_000_000


def test_profiles_only_name_datasets_that_exist() -> None:
    for name, members in datasets.PROFILES.items():
        assert members, name
        assert all(n in datasets.BY_NAME for n in members), name


def test_a_byo_dataset_says_it_cannot_be_fetched(tmp_path) -> None:
    # None exists yet; this is the shape of the case, so the message is right
    # when the first one arrives (the CAS sets).
    store = datasets.Stash(tmp_path)
    byo = datasets.Dataset(
        name="templates/retro.templates.cas.json.gz", url=None, bytes=0,
        tier="byo", collection="retro_templates",
    )  # fmt: skip
    with pytest.raises(datasets.StashError, match="supplied by hand"):
        store.fetch(byo)


def test_a_detached_drive_is_an_error_not_an_empty_stash(tmp_path) -> None:
    # The whole point of the stash is not re-downloading. A stash silently
    # created under a dead mount point would do exactly that, quietly.
    with pytest.raises(datasets.StashError, match="is the drive attached"):
        datasets.Stash.find(tmp_path / "not-mounted" / "askcos-stash")
    # A missing directory whose parent is there is fine: that is a first run.
    assert datasets.Stash.find(tmp_path / "askcos-stash").root.name == "askcos-stash"


def test_the_environment_can_name_another_stash(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ASKCOS_STASH", str(tmp_path / "elsewhere"))
    assert datasets.Stash.find().root == tmp_path / "elsewhere"


def _stash_a_file(tmp_path, body: bytes = b"gzipped, honestly") -> tuple[datasets.Stash, datasets.Dataset]:
    store = datasets.Stash(tmp_path)
    dataset = datasets.BY_NAME["historian/historian.bkms_metabolic.json.gz"]
    path = store.path_for(dataset.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    store.record(dataset, path)
    return store, dataset


def test_what_is_recorded_is_what_was_fetched(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    entry = store.entry(dataset.name)
    assert entry is not None
    assert entry.sha256 == datasets.sha256_of(store.path_for(dataset.name))
    assert entry.url == dataset.url and entry.tier == dataset.tier
    assert store.verify(dataset.name)


def test_a_truncated_file_does_not_pass_as_the_real_one(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    store.path_for(dataset.name).write_bytes(b"gzipped, hon")  # an interrupted download
    assert not store.verify(dataset.name)


def test_a_file_swapped_under_its_name_does_not_pass_either(tmp_path) -> None:
    # Same length, different contents: the size check cannot see this, which
    # is why the digest is recorded at all.
    store, dataset = _stash_a_file(tmp_path)
    store.path_for(dataset.name).write_bytes(b"gzipped, dubious!")
    assert len(b"gzipped, dubious!") == len(b"gzipped, honestly")
    assert not store.verify(dataset.name)


def test_a_file_without_its_sidecar_is_not_in_the_stash(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    store.sidecar_for(dataset.name).unlink()
    assert store.entry(dataset.name) is None and not store.verify(dataset.name)


def test_an_unreadable_sidecar_is_not_trusted(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    store.sidecar_for(dataset.name).write_text("{ not json")
    assert store.entry(dataset.name) is None


def test_a_sidecar_without_its_file_is_not_in_the_stash(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    store.path_for(dataset.name).unlink()
    assert store.entry(dataset.name) is None


def test_fetch_does_not_download_what_is_already_verified(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    # No network and no curl needed: a verified file short-circuits.
    entry = store.fetch(dataset)
    assert entry.sha256 == datasets.sha256_of(store.path_for(dataset.name))


def test_entries_only_lists_what_is_really_there(tmp_path) -> None:
    store, dataset = _stash_a_file(tmp_path)
    assert [e.name for e in store.entries()] == [dataset.name]


def test_the_sidecar_is_readable_by_anything_that_reads_json(tmp_path) -> None:
    # It outlives this code: somebody with the drive and no checkout should be
    # able to see what each file is and where it came from.
    store, dataset = _stash_a_file(tmp_path)
    raw = json.loads(store.sidecar_for(dataset.name).read_text())
    assert set(raw) == {"name", "sha256", "bytes", "url", "tier", "fetched"}


def test_wanted_resolves_names_and_profiles_and_refuses_the_rest() -> None:
    assert datasets.wanted(None, None) == datasets.wanted(None, "bkms")
    named = datasets.wanted(["templates/forward.templates.json.gz"], None)
    assert [d.name for d in named] == ["templates/forward.templates.json.gz"]
    with pytest.raises(datasets.StashError, match="no such dataset"):
        datasets.wanted(["templates/nope.json.gz"], None)
    with pytest.raises(datasets.StashError, match="no such profile"):
        datasets.wanted(None, "everything")


def test_the_unpriced_profile_is_the_priced_one_without_the_catalogues() -> None:
    """Why it exists: `custom_buyables` cannot un-buy anything.

    Upstream's `is_terminal` reads `bool(ppg) or smiles in custom_buyables`,
    so the list is additive. Naming a table's leaves while the catalogues are
    seeded leaves the precursors above them purchasable, and the search still
    stops one step in — measured, as a confirmed run that went no deeper than
    the catalogue-only one. Removing the catalogues is what makes the explicit
    list the only answer to "is this purchasable".
    """
    priced, unpriced = datasets.PROFILES["bkms"], datasets.PROFILES["bkms_unpriced"]
    assert set(unpriced) < set(priced)
    assert not any(n.startswith("buyables/") for n in unpriced)
    assert set(priced) - set(unpriced) == {n for n in priced if n.startswith("buyables/")}
