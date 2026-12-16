from django.db import models
from treebeard.mp_tree import MP_Node


class Edition(models.Model):
    """One year's Tariff Schedule (Cetvel Sürümü). A draft until first published."""

    year = models.PositiveSmallIntegerField(unique=True)
    is_current = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)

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
    description_detail = models.TextField(blank=True)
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
