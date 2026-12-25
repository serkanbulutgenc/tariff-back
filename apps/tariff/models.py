from django.db import models
from treebeard.mp_tree import MP_Node


class Edition(models.Model):
    """One year's Tariff Schedule (Cetvel Sürümü). A draft until first published."""

    year = models.PositiveSmallIntegerField(unique=True)
    is_current = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    # Counts changes to item fields after the import; part of the cache tag.
    items_revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["is_current"],
                condition=models.Q(is_current=True),
                name="tariff_single_current_edition",
            ),
        ]

    def __str__(self):
        return str(self.year)


class Level(models.TextChoices):
    SECTION = "section"
    CHAPTER = "chapter"
    HEADING = "heading"
    SUBHEADING = "subheading"
    GTIP = "gtip"
    GROUPING = "grouping"


class Unit(models.TextChoices):
    """The closed list of Ölçü Birimi. "Birim yok" is a value; blank is not filled."""

    ADET = "Adet", "Adet"
    ADET_100 = "100 Adet", "100 Adet"
    ADET_1000 = "1000 Adet", "1000 Adet"
    CIFT = "Çift", "Çift"
    BAS = "Baş", "Baş"
    HUCRE_ADEDI = "Hücre adedi", "Hücre adedi"
    METRE = "Metre", "Metre"
    M2 = "m2", "m2"
    M3 = "m3", "m3"
    M3_1000 = "1000 m3", "1000 m3"
    LITRE = "Litre", "Litre"
    LITRE_SAF_ALKOL = "Litre saf alkol (%100)", "Litre saf alkol (%100)"
    GRAM = "Gram", "Gram"
    KARAT = "Karat", "Karat"
    GRAM_FISSILE = "Gram fissile izotop", "Gram fissile izotop"
    KG_N = "Kg N", "Kg N"
    KG_K2O = "Kg K2O", "Kg K2O"
    KG_KOH = "Kg KOH", "Kg KOH"
    KG_NAOH = "Kg NaOH", "Kg NaOH"
    KG_P2O5 = "Kg P2O5", "Kg P2O5"
    KG_H2O2 = "Kg H2O2", "Kg H2O2"
    KG_U = "Kg U", "Kg U"
    KG_METIL_AMIN = "Kg metil amin", "Kg metil amin"
    KG_90_KURU = "Kg %90 kuru ürün", "Kg %90 kuru ürün"
    KG_NET_KURU = "Kg net kurutulmuş ağırlık", "Kg net kurutulmuş ağırlık"
    KG_KOLIN_KLORUR = "Kg kolin klorür", "Kg kolin klorür"
    KWH_1000 = "1000 kWh", "1000 kWh"
    TJ = "TJ", "TJ"
    GT = "GT", "GT"
    CT_L = "ct/l", "ct/l"
    T_CO2 = "t CO2", "t CO2"
    YOK = "Birim yok", "Birim yok"


class Node(MP_Node):
    """A row of an edition's tariff tree. Sibling order is the path order."""

    edition = models.ForeignKey(
        Edition,
        on_delete=models.CASCADE,
        related_name="nodes",
    )
    level = models.CharField(max_length=10, choices=Level)
    # Digits only; empty for sections and grouping rows.
    code = models.CharField(max_length=12, blank=True)
    section_no = models.PositiveSmallIntegerField(null=True, blank=True)
    name = models.TextField()
    # Açıklama, markdown. Sections and coded nodes.
    description_detail = models.TextField(blank=True)
    # GTİP only, both. Never used by the calculator.
    unit = models.CharField(max_length=40, choices=Unit, blank=True)
    # Kanuni Vergi Haddi, percent; 0 is a value and it may exceed 100.
    legal_limit = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
    )
    # Elle Düzeltme, per field: an import never replaces such a value.
    description_by_hand = models.BooleanField(default=False)
    unit_by_hand = models.BooleanField(default=False)
    legal_limit_by_hand = models.BooleanField(default=False)
    # The last Yönetici edit. The Hesap's id only, as in TariffJob.actor_id.
    edited_at = models.DateTimeField(null=True, blank=True)
    edited_by_id = models.PositiveBigIntegerField(null=True, blank=True)
    # Not "is_leaf", which is a treebeard method.
    leaf = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "code"],
                condition=~models.Q(code=""),
                name="tariff_unique_code_per_edition",
            ),
            models.UniqueConstraint(
                fields=["edition", "section_no"],
                name="tariff_unique_section_no_per_edition",
            ),
        ]

    def __str__(self):
        return f"{self.code or self.section_no or ''} {self.name}".strip()


# Every edition's dictionary has this group; its rate is the general one.
GENERAL_GROUP = "DU"


class OriginGroup(models.Model):
    """Countries sharing a rate (Menşe Grubu); each edition has its own set."""

    edition = models.ForeignKey(
        Edition,
        on_delete=models.CASCADE,
        related_name="origin_groups",
    )
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "code"],
                name="tariff_unique_group_code_per_edition",
            ),
        ]

    def __str__(self):
        return self.code


class Rate(models.Model):
    """The customs duty rate of a GTİP for one origin group."""

    node = models.ForeignKey(Node, on_delete=models.CASCADE, related_name="rates")
    group = models.ForeignKey(
        OriginGroup,
        on_delete=models.CASCADE,
        related_name="rates",
    )
    calculable = models.BooleanField()
    # Percent; null exactly when not calculable.
    rate = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    # The source cell as written; required when not calculable.
    raw = models.TextField(blank=True)
    emy_rate = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["node", "group"],
                name="tariff_unique_rate_per_node_and_group",
            ),
        ]

    def __str__(self):
        return f"{self.node_id}/{self.group_id}"
