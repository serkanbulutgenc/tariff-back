"""The synthetic data package, and the steps that load and publish it."""

from pathlib import Path

from django.core.management import call_command

PACKAGE = Path(__file__).parent / "fixtures" / "synthetic"
TREE = PACKAGE / "tree.json"
RATES = PACKAGE / "rates.csv"
GROUPS = PACKAGE / "groups.csv"


def load_synthetic(year=2026, tree=TREE):
    """Draft edition with the tree and the rates."""
    call_command("import_tariff", str(tree), edition=year)
    call_command("import_rates", str(RATES), edition=year)


def publish_synthetic(year=2026, tree=TREE):
    load_synthetic(year, tree)
    call_command("publish_edition", year)


def load_no_rates(directory, year):
    """What a tree without any GTİP needs before it can be published."""
    (directory / "groups.csv").write_text(
        "code,name,description,order\nDU,Diğer Ülkeler,,1\n",
        encoding="utf-8",
    )
    rates = directory / "rates.csv"
    rates.write_text("code,group,calculable,rate,raw,emy_rate\n", encoding="utf-8")
    call_command("import_rates", str(rates), edition=year)
