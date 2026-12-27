"""Write the year's tariff tree file from its Excel sheets.

    python -m tools.build_tree SOURCE_DIR LAST_TREE OUT_JSON

SOURCE_DIR holds the "... TGTC" folder, one sheet per Fasıl. LAST_TREE is last
year's tree file, which gives the Bölümler and Fasıllar. Read the summary, then
check the result with
``manage.py import_tariff OUT_JSON --edition YEAR --dry-run``. A sheet can lag
behind the rate lists: ``import_rates --dry-run`` names the codes the tree lacks.
"""

from __future__ import annotations

import sys
from pathlib import Path

from tools.extract_items.extract import ExtractError

from .build import build


def main(argv: list[str]) -> int:
    if len(argv) != 3:  # noqa: PLR2004
        sys.stderr.write(f"{__doc__}\n")
        return 2
    source, last, out = (Path(value) for value in argv)
    if out.resolve() == last.resolve():
        sys.stderr.write("OUT_JSON must not be LAST_TREE.\n")
        return 2
    try:
        report = build(source, last, out)
    except ExtractError as exc:
        sys.stderr.write(f"Nothing was written:\n{exc}\n")
        return 1
    sys.stdout.write(f"{report}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
