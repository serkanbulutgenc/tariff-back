"""Fill the Ülke from ``countries.csv``.

A migration runs once: a change to the file needs a new migration like this one.
"""

import csv
from pathlib import Path

from django.db import migrations

COUNTRIES = Path(__file__).parent.parent / "countries.csv"


def load(apps, schema_editor):
    country = apps.get_model("tariff", "Country")
    with COUNTRIES.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            country.objects.update_or_create(
                code=row["code"],
                defaults={"name": row["name"]},
            )


class Migration(migrations.Migration):
    dependencies = [("tariff", "0005_country_membership")]

    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
