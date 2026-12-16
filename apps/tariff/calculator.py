"""Sample tax calculation for a GTİP, from a calculable customs duty rate."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP
from decimal import Decimal
from typing import TYPE_CHECKING
from typing import NoReturn

from django.conf import settings
from ninja.errors import ValidationError

from .queries import decimal_text

if TYPE_CHECKING:
    from .models import Node
    from .models import Rate

# Plain decimal text: no sign, exponent or thousands separator.
AMOUNT_PATTERN = re.compile(r"[0-9]{1,13}(\.[0-9]{1,2})?")
PERCENT_PATTERN = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3})?")
MAX_PERCENT = 100

EMY_WARNING = "EMY dahil değil; KDV matrahı eksik olabilir."
IGV_WARNING = (
    "GTİP'e özel İlave Gümrük Vergisi (İGV) hesaba dahil değildir; "
    "yalnızca girdiğiniz oran kullanılır."
)
STAMP_DUTY_WARNING = "Damga Vergisi ayrıca uygulanır; bu hesaba dahil değildir."


def reject(field: str, message: str) -> NoReturn:
    """Raise a 422 pointing at one field, in the shape of schema errors."""
    error = {"type": "value_error", "loc": ["body", field], "msg": message}
    raise ValidationError([error])


def parse_cif(text: str) -> Decimal:
    if not AMOUNT_PATTERN.fullmatch(text) or not Decimal(text):
        message = "CIF değeri sıfırdan büyük bir tutar olmalı (en çok 2 ondalık)."
        reject("cif", message)
    return Decimal(text)


def parse_igv_rate(text: str) -> Decimal:
    if not PERCENT_PATTERN.fullmatch(text) or Decimal(text) > MAX_PERCENT:
        message = "İGV oranı 0 ile 100 arasında olmalı (en çok 3 ondalık)."
        reject("igv_rate", message)
    return Decimal(text)


def parse_kdv_rate(text: str) -> Decimal:
    if text not in settings.KDV_RATES:
        message = "KDV oranı listedeki oranlardan biri olmalı."
        reject("kdv_rate", message)
    return Decimal(text)


def offered_rate(node: Node, group: str) -> Rate:
    """The rate of ``group``, if a visitor may choose it for this GTİP.

    Only calculable groups are offered. A GTİP without any is not calculable
    as a whole; its rate is returned so that its source text can be shown.
    """
    rates = {rate.group.code: rate for rate in node.rates.select_related("group")}
    rate = rates.get(group)
    offered = rate is not None and (
        rate.calculable or not any(other.calculable for other in rates.values())
    )
    if not offered:
        message = "Bu GTİP için bu Menşe Grubu seçilemez."
        reject("group", message)
    return rate


def calculate(
    rate: Rate,
    cif: Decimal,
    kdv_rate: Decimal,
    igv_rate: Decimal,
) -> tuple[list[dict], list[str]]:
    """The result lines and warnings. ``rate`` must be calculable.

    Every line is rounded to kuruş, and totals add the rounded lines.
    """
    cif = _round(cif)
    gv = _percent_of(cif, rate.rate)
    igv = _percent_of(cif, igv_rate)
    kdv_base = cif + gv + igv
    kdv = _percent_of(kdv_base, kdv_rate)
    total_tax = gv + igv + kdv

    lines = [
        _line("cif", "CIF değeri", "input", cif),
        _line("gv", "Gümrük Vergisi", "data", gv, rate.rate),
        _line("igv", "İlave Gümrük Vergisi", "input", igv, igv_rate),
        _line("kdv_base", "KDV matrahı", "computed", kdv_base),
        _line("kdv", "KDV", "selection", kdv, kdv_rate),
        _line("total_tax", "Toplam vergi", "computed", total_tax),
        _line("total_cost", "Toplam maliyet", "computed", cif + total_tax),
    ]
    warnings = []
    if rate.emy_rate is not None:
        label = "Ek Mali Yükümlülük"
        lines.append(_line("emy", label, "excluded", None, rate.emy_rate))
        warnings.append(EMY_WARNING)
    lines.append(_line("stamp_duty", "Damga Vergisi", "excluded", None))
    warnings += [IGV_WARNING, STAMP_DUTY_WARNING]
    return lines, warnings


def _round(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _percent_of(amount: Decimal, percent: Decimal) -> Decimal:
    return _round(amount * percent / 100)


def _line(
    key: str,
    label: str,
    source: str,
    amount: Decimal | None,
    rate: Decimal | None = None,
) -> dict:
    return {
        "key": key,
        "label": label,
        "rate": decimal_text(rate),
        "amount": None if amount is None else f"{amount:f}",
        "source": source,
    }
