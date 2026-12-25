"""Write the items file from the year's Excel files and tariff tree.

    python -m tools.extract_items SOURCE_DIR TREE_JSON OUT_CSV

SOURCE_DIR holds the "... TGTC" and "... FASIL NOTLARI" folders. The tree says
which Fasıl belongs to which Bölüm, and what the file's codes are compared with.
Check the result with ``manage.py import_items OUT_CSV --edition YEAR --dry-run``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .extract import ExtractError
from .extract import extract


def main(argv: list[str]) -> int:
    if len(argv) != 3:  # noqa: PLR2004
        sys.stderr.write(f"{__doc__}\n")
        return 2
    source, tree, out = (Path(value) for value in argv)
    try:
        report = extract(source, tree, out)
    except ExtractError as exc:
        sys.stderr.write(f"Nothing was written:\n{exc}\n")
        return 1
    sys.stdout.write(f"{report}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
