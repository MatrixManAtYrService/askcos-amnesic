"""The buyables, one file a vendor.

    catalogue.py <out dir> <name>=<file.json.gz> ...     in upstream's load order

Upstream seeds one collection from four files, a later file replacing an
earlier one's row of the same `_id` (`askcos_verify.buyables.collapse`,
checked against the collection row for row: docs/equivalence/pricer.md).
An `_id` is a hash over the compound and the vendor, so no row of one
vendor replaces another's, and the collection is exactly the vendors' rows
put together. This writes each vendor's, with the three columns a lookup
answers from, in the order the whole file has them, and `census.json`
saying how many each holds.
"""

import json
import sys
from pathlib import Path

from askcos_verify import buyables

out = Path(sys.argv[1])
files = [tuple(one.split("=", 1)) for one in sys.argv[2:]]
rows, census = buyables.collapse(files)
source = buyables.COLUMNS.index("source")
by: dict[str, list[tuple]] = {}
for row in rows:
    if not row[source]:
        raise SystemExit("a row with no source: which vendor's file would it go in?")
    by.setdefault(row[source], []).append(row)
for code, mine in sorted(by.items()):
    buyables.write(mine, out / f"{code}.parquet", columns=buyables.ANSWER)
(out / "census.json").write_text(
    json.dumps({"rows": census.rows, "sources": {code: len(mine) for code, mine in sorted(by.items())}}, indent=1) + "\n"
)
