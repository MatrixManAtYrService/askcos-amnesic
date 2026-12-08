"""Upstream's seed data: a manifest, and a stash that keeps it off the fermenter.

**Fermenters are disposable.** Anything that is not code and has to survive a
session lives on a drive attached to the laptop, not on a VM's disk. The
fermenter is working memory: it can be deleted and remade, and what it needs
is copied back in. So this module downloads once, to the stash, and a
fermenter is seeded from there.

The stash is a directory — by default `/Volumes/Extreme/askcos-stash`,
`$ASKCOS_STASH` otherwise. Each file sits under its upstream name with a
sidecar recording what was fetched, from where, how big it was and its
sha256. Upstream publishes no checksums, so the first fetch *establishes* one
and later fetches check against it: that turns "the same file" from a hope
into something the stash can answer.

The drive is exFAT, so nothing here uses symlinks, permissions or
case-sensitive names (the keys are upstream's own lowercase paths).

**Licence tiers are data, not policy.** Upstream's `scripts/download_data.sh`
fetches twenty files with no distinction between them, but they are not all
equally redistributable: most are MIT or "free use", the Reaxys sets are
CC BY-NC 4.0, the vendor buyables catalogs have terms nobody published, and
the CAS sets are not downloadable at all. Downloading upstream's own files to
run upstream locally is not redistribution, so nothing here gates on a tier
today. The tier is recorded because the thing that will gate on it — an
enabled-datasets switch in the amnesic UI, one set on by default, one behind
accepting terms, one greyed out with a link saying how to bring your own —
needs this to already be true of the data. `byo` is the shape that case
takes here: a dataset with no `url`, supplied by the person instead. None
exist yet, and `fetch` says so rather than pretending.

Sizes are what the servers reported on 2026-11-29; the whole set is 776 MB,
which is small because the weights are not here. Those come through nix
(`nix/weights`), content-addressed by their own hashes.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

DEFAULT_ROOT = Path("/Volumes/Extreme/askcos-stash")
SIDECAR = ".stashed.json"

# What a tier means for *distribution*, which is the only thing it means.
TIERS = {
    "open": "MIT or 'free use' per upstream's own papers: redistributable with attribution",
    "noncommercial": "CC BY-NC 4.0 (the Reaxys sets): redistributable, non-commercial use only",
    "vendor": "catalog data upstream obtained from vendors; terms never published, so local use only",
    "unverified": "upstream publishes it, but what it contains or inherits is not established",
    "byo": "never hosted here: the person supplies the file",
}


@dataclasses.dataclass(frozen=True)
class Dataset:
    """One of upstream's seed files, and what it is for.

    `collection` and `mode` are transcribed from upstream's `deploy.sh`
    (`seed-db`), because how a file is loaded is part of what it is: the
    buyables are upserted from four files into one collection, and loading
    them in another order or with `insert` would give a different database.
    """

    name: str  # upstream's own path under data/db, which is also the stash key
    url: str | None  # None: the byo tier, the person supplies it
    bytes: int
    tier: str
    collection: str
    mode: str = "insert"  # insert or upsert, as deploy.sh does it
    database: str = "askcos"
    note: str = ""

    @property
    def megabytes(self) -> float:
        return round(self.bytes / 1e6, 1)


def _d(name: str, url: str, size: int, tier: str, collection: str, **kw: object) -> Dataset:
    return Dataset(name=name, url=url, bytes=size, tier=tier, collection=collection, **kw)  # type: ignore[arg-type]


# Transcribed from askcos2_core's scripts/download_data.sh and deploy.sh at
# commit c768e56. The URLs are Dropbox's, with the `rlkey` each needs.
MANIFEST: tuple[Dataset, ...] = (
    # -- buyables: four files, upserted into one collection, in this order ---
    _d(
        "buyables/mcule_buyables_fd2.json.gz",
        "https://www.dropbox.com/scl/fi/1ikitf6n1lylyq3eroqxp/mcule_buyables_fd2_prop_new.json.gz?rlkey=2rjslc4n7gvvplsznx05vom4i&dl=1",
        13_875_000, "vendor", "buyables", mode="upsert",
        note="first of the four: deploy.sh drops the collection here and upserts the rest",
    ),
    _d(
        "buyables/chembridge_buyables.json.gz",
        "https://www.dropbox.com/scl/fi/v5jayotulkdueiebck39g/chembridge_buyables_prop_new.json.gz?rlkey=zj3ncebc29ohzmhenj8fmeeo2&dl=1",
        795_000, "vendor", "buyables", mode="upsert",
    ),
    _d(
        "buyables/chemspace_buyables_2026Oct.json.gz",
        "https://www.dropbox.com/scl/fi/s1b4xmfeuycbryphea4jr/chemspace_buyables_2026Oct.json.gz?rlkey=gtt55g5nh35oc9s3z85lm7iju&st=mo7avd9f&dl=1",
        13_084_000, "vendor", "buyables", mode="upsert",
    ),
    _d(
        "buyables/buyables.json.gz",
        "https://www.dropbox.com/scl/fi/jaqo5r8jji7n19ijrohj1/buyables_ori_prop_new2.json.gz?rlkey=lnbcj7t1ygrjgqi3g7a7vshz2&st=krp61fnf&dl=1",
        16_216_000, "vendor", "buyables", mode="upsert",
        note="the 2017 catalogs: eMolecules, Sigma-Aldrich, LabNetwork",
    ),
    # -- the chemical historian ---------------------------------------------
    _d(
        "historian/chemicals.json.gz",
        "https://www.dropbox.com/scl/fi/q1895i8f3rnjywa1n6d35/chemicals.json.gz?rlkey=vm63mwm29h1oc63pzqmk9qm87&dl=1",
        405_153_000, "unverified", "chemicals",
        note="the largest file, and derived counts rather than reaction records",
    ),
    _d(
        "historian/historian.bkms_metabolic.json.gz",
        "https://www.dropbox.com/scl/fi/rdp6h7zbt4r10g2ks7qjc/historian.bkms_metabolic.json.gz?rlkey=yciksi7hosoqdon23o0zrkty6&dl=1",
        104_000, "open", "chemicals",
        note="the enzymatic set this repo's comparison uses",
    ),
    _d(
        "historian/historian.pistachio.json.gz",
        "https://www.dropbox.com/scl/fi/uf4kn1ltuyjrt78nrgkej/historian.pistachio.json.gz?rlkey=h6tmamfp5hdszon7npnqbn6bm&dl=1",
        12_400_000, "unverified", "chemicals",
        note="derived from NextMove's Pistachio; the model is 'free use', these counts are not stated",
    ),
    _d(
        "historian/historian.uspto_higher_level.json.gz",
        "https://www.dropbox.com/scl/fi/zkjcmhanhwwkzr8bmucv9/historian.uspto_higher_level.json.gz?rlkey=882kdr573rfbw8t9orr12iqop&st=licazbst&dl=1",
        8_600_000, "open", "chemicals",
    ),
    # -- reaction precedents -------------------------------------------------
    _d(
        "historian/reactions.bkms_metabolic.json.gz",
        "https://www.dropbox.com/scl/fi/67tc0zicbe5hpay9cisi1/reactions.bkms_metabolic.json.gz?rlkey=kx5577t58enil05nqembqpa96&dl=1",
        2_700_000, "open", "reactions", mode="upsert",
    ),
    _d(
        "historian/reactions.USPTO_FULL.json.gz",
        "https://www.dropbox.com/scl/fi/19h8ip139l2o1dyu95uog/reactions.USPTO_FULL.json.gz?rlkey=6lyepgx5oiei0gct6i5miuyuy&dl=1",
        169_500_000, "open", "reactions", mode="upsert",
    ),
    _d(
        "historian/reactions.pistachio.json.gz",
        "https://www.dropbox.com/scl/fi/1tzblq7b92ld8q5cy7w19/reactions.pistachio.min.json.gz?rlkey=p2ug9qvj78q1efdx3xmfabv3h&dl=1",
        36_300_000, "unverified", "reactions", mode="upsert",
        note="upstream's papers say Pistachio reaction data is not shared, yet this is in the public download",
    ),
    _d(
        "historian/reactions.uspto_higher_level.json.gz",
        "https://www.dropbox.com/scl/fi/1r4viq2ptfb8fnedv75xv/reactions.uspto_higher_level.json.gz?rlkey=z6b3pvyxw7jzchbyagtdb0ts7&st=8fhqms4r&dl=1",
        33_400_000, "open", "reactions", mode="upsert",
    ),
    # -- retro template sets -------------------------------------------------
    _d(
        "templates/retro.templates.bkms_metabolic.json.gz",
        "https://www.dropbox.com/scl/fi/7wvn1d0kp3excrnbvlrm0/retro.templates.bkms_metabolic.json.gz?rlkey=qqzdm8sdrnlaca6ad9jo9aqa3&dl=1",
        500_000, "open", "retro_templates",
        note="the set the committed goldens were recorded against",
    ),
    _d(
        "templates/retro.templates.pistachio.json.gz",
        "https://www.dropbox.com/scl/fi/rbws4la330itj1mp69pmn/retro.templates.pistachio.json.gz?rlkey=8dcgei1h1f2k534fiyw92062e&dl=1",
        17_500_000, "open", "retro_templates",
        note="abstracted rules, not reaction records; Table 2 of the 2025 paper says 'free use'",
    ),
    _d(
        "templates/retro.templates.pistachio_ringbreaker.json.gz",
        "https://www.dropbox.com/scl/fi/axbxwxa0o9stkvhvjos98/retro.templates.pistachio_ringbreaker.json.gz?rlkey=grzwpo6gkh788d2bu8g8k89an&dl=1",
        2_400_000, "open", "retro_templates",
    ),
    _d(
        "templates/retro.templates.reaxys.json.gz",
        "https://www.dropbox.com/scl/fi/31hc3r6w1atwqqrh2mfm1/retro.templates.reaxys.json.gz?rlkey=w8dgkympjlcll51299k6nbv12&dl=1",
        36_300_000, "noncommercial", "retro_templates",
        note="CC BY-NC 4.0, and upstream's default model: the one a UI must gate",
    ),
    _d(
        "templates/retro.templates.reaxys_biocatalysis.json.gz",
        "https://www.dropbox.com/scl/fi/yf97rfpxul9sxb6r1bqdb/retro.templates.reaxys_biocatalysis.json.gz?rlkey=kj11a60gu3zch2b802bgzq0ui&dl=1",
        600_000, "noncommercial", "retro_templates",
    ),
    _d(
        "templates/retro.templates.uspto_higher_level.json.gz",
        "https://www.dropbox.com/scl/fi/n5bjft6tln7t6or9mf44s/retro.templates.uspto_higher_level.json.gz?rlkey=6tvypzqa1kk72bgtmp25tguub&st=8611y73e&dl=1",
        6_100_000, "open", "retro_templates",
    ),
    _d(
        "templates/forward.templates.json.gz",
        "https://www.dropbox.com/scl/fi/7u0dbhknyjcxd8khgqbh4/forward.templates.json.gz?rlkey=whcy472tmzr6k02n2jnm0b9ei&dl=1",
        500_000, "open", "forward_templates",
    ),
    _d(
        "references/site_selectivity.refs.json.gz",
        "https://www.dropbox.com/scl/fi/y9qxa5js03gf6unaudu05/site_selectivity.refs.json.gz?rlkey=sg8uxjo92rsxkek6t2d8vwp69&dl=1",
        100_000, "open", "refs",
    ),
)

BY_NAME = {d.name: d for d in MANIFEST}

# What to fetch, by what it is for.
PROFILES: dict[str, tuple[str, ...]] = {
    # What this repo's comparison needs and nothing more: the free enzymatic
    # set, plus the buyables, because without them nothing is purchasable and
    # a tree search has to be told what to stop at (increment 5's
    # `custom_buyables`).
    "bkms": (
        "templates/retro.templates.bkms_metabolic.json.gz",
        "historian/historian.bkms_metabolic.json.gz",
        "historian/reactions.bkms_metabolic.json.gz",
        "buyables/mcule_buyables_fd2.json.gz",
        "buyables/chembridge_buyables.json.gz",
        "buyables/chemspace_buyables_2026Oct.json.gz",
        "buyables/buyables.json.gz",
    ),
    # The same, without the catalogues, for a comparison that supplies
    # buyability as an explicit input instead. `custom_buyables` is additive —
    # upstream's `is_terminal` reads `bool(ppg) or smiles in custom_buyables` —
    # so naming the leaves while the catalogues are seeded changes nothing:
    # the precursors above them are purchasable anyway and the search still
    # stops one step in. Taking the catalogues out is what makes the explicit
    # list the only answer to "is this purchasable", and so the only thing
    # that decides the shape of the tree.
    "bkms_unpriced": (
        "templates/retro.templates.bkms_metabolic.json.gz",
        "historian/historian.bkms_metabolic.json.gz",
        "historian/reactions.bkms_metabolic.json.gz",
    ),
    # `bkms`, and the general-chemistry set beside it. Only its templates:
    # they are what `expand_one` reads from Mongo for a template's record.
    # Its historian files are a different question, with terms not stated.
    "pistachio": (
        "templates/retro.templates.bkms_metabolic.json.gz",
        "templates/retro.templates.pistachio.json.gz",
        "historian/historian.bkms_metabolic.json.gz",
        "historian/reactions.bkms_metabolic.json.gz",
        "buyables/mcule_buyables_fd2.json.gz",
        "buyables/chembridge_buyables.json.gz",
        "buyables/chemspace_buyables_2026Oct.json.gz",
        "buyables/buyables.json.gz",
    ),
    # `bkms`, and upstream's default set beside it, as `pistachio` above.
    "reaxys": (
        "templates/retro.templates.bkms_metabolic.json.gz",
        "templates/retro.templates.reaxys.json.gz",
        "historian/historian.bkms_metabolic.json.gz",
        "historian/reactions.bkms_metabolic.json.gz",
        "buyables/mcule_buyables_fd2.json.gz",
        "buyables/chembridge_buyables.json.gz",
        "buyables/chemspace_buyables_2026Oct.json.gz",
        "buyables/buyables.json.gz",
    ),
    "open": tuple(d.name for d in MANIFEST if d.tier == "open"),
    "all": tuple(d.name for d in MANIFEST if d.url),
}


class StashError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class Entry:
    """What the stash holds for one dataset, from its sidecar."""

    name: str
    sha256: str
    bytes: int
    url: str | None
    tier: str
    fetched: str

    @property
    def megabytes(self) -> float:
        return round(self.bytes / 1e6, 1)


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            digest.update(block)
    return digest.hexdigest()


class Stash:
    """A directory of fetched data that outlives every fermenter.

    Deliberately not a ferment shelf: a shelf is mounted into a VM from its
    Lima host, and this drive is attached to the laptop instead. The same
    idea — keys, data, a little JSON beside each — without needing the host
    that runs the VMs to be the host that holds the disk.
    """

    def __init__(self, root: Path):
        self.root = root

    @classmethod
    def find(cls, root: Path | str | None = None) -> Stash:
        """The stash named, or `$ASKCOS_STASH`, or the default drive.

        Raises if the directory's parent is not there, because that is what a
        detached drive looks like and a stash silently created under an empty
        mount point would quietly re-download everything.
        """
        chosen = Path(root or os.environ.get("ASKCOS_STASH") or DEFAULT_ROOT)
        if not chosen.exists() and not chosen.parent.is_dir():
            raise StashError(
                f"no stash at {chosen} and nothing at {chosen.parent}: is the drive attached? "
                "($ASKCOS_STASH names another place)"
            )
        return cls(chosen)

    def path_for(self, name: str) -> Path:
        return self.root / name

    def sidecar_for(self, name: str) -> Path:
        return self.root / f"{name}{SIDECAR}"

    def entry(self, name: str) -> Entry | None:
        side = self.sidecar_for(name)
        if not side.exists() or not self.path_for(name).exists():
            return None
        try:
            raw = json.loads(side.read_text())
            return Entry(
                name=raw["name"], sha256=raw["sha256"], bytes=raw["bytes"],
                url=raw.get("url"), tier=raw.get("tier", "unverified"), fetched=raw["fetched"],
            )  # fmt: skip
        except (json.JSONDecodeError, KeyError):
            return None

    def entries(self) -> Iterator[Entry]:
        for dataset in MANIFEST:
            found = self.entry(dataset.name)
            if found is not None:
                yield found

    def verify(self, name: str) -> bool:
        """Is what is on the drive what the sidecar says it is?

        Checks the size first, which is free, and the digest only then: the
        failure this is really for is a download that stopped halfway, and a
        truncated file is the wrong length before it is the wrong hash.
        """
        found = self.entry(name)
        if found is None:
            return False
        path = self.path_for(name)
        if path.stat().st_size != found.bytes:
            return False
        return sha256_of(path) == found.sha256

    def record(self, dataset: Dataset, path: Path) -> Entry:
        entry = Entry(
            name=dataset.name,
            sha256=sha256_of(path),
            bytes=path.stat().st_size,
            url=dataset.url,
            tier=dataset.tier,
            fetched=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        )
        self.sidecar_for(dataset.name).write_text(
            json.dumps(dataclasses.asdict(entry), indent=2, sort_keys=True) + "\n"
        )
        return entry

    def fetch(self, dataset: Dataset, *, again: bool = False, quiet: bool = False) -> Entry:
        """Put `dataset` in the stash, downloading it only if it isn't there.

        Downloads to a temporary name in the same directory and renames when
        it is whole, so an interrupted fetch leaves nothing that a later run
        would mistake for the file.
        """
        if dataset.url is None:
            raise StashError(
                f"{dataset.name} is {dataset.tier}: nobody hosts it for us, so it has to be "
                "supplied by hand (there is no such dataset yet; this is the shape of that case)"
            )
        if not again and self.verify(dataset.name):
            found = self.entry(dataset.name)
            assert found is not None
            return found
        path = self.path_for(dataset.name)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(path.suffix + ".part")
        argv = [
            "curl", "--fail", "--location", "--retry", "3", "--retry-delay", "2",
            "--connect-timeout", "30", "--speed-time", "120", "--speed-limit", "1024",
            # A generic client name on purpose: nothing about the person who
            # ran this belongs in a request to someone else's server.
            "--user-agent", "askcos2_amnesic-verify/0.1",
            "--output", str(part), dataset.url,
        ]  # fmt: skip
        if quiet:
            argv.insert(1, "--silent")
        else:
            argv.insert(1, "--progress-bar")
        out = subprocess.run(argv, text=True, capture_output=quiet)
        if out.returncode != 0:
            part.unlink(missing_ok=True)
            raise StashError(f"fetching {dataset.name} failed: {(out.stderr or '').strip()[-500:]}")
        part.replace(path)
        return self.record(dataset, path)


def wanted(names: list[str] | None, profile: str | None) -> list[Dataset]:
    """The datasets a command was asked for: names, or a profile, or `bkms`."""
    if names:
        unknown = [n for n in names if n not in BY_NAME]
        if unknown:
            raise StashError(f"no such dataset: {', '.join(unknown)}")
        return [BY_NAME[n] for n in names]
    chosen = profile or "bkms"
    if chosen not in PROFILES:
        raise StashError(f"no such profile: {chosen} (have {', '.join(sorted(PROFILES))})")
    return [BY_NAME[n] for n in PROFILES[chosen]]
