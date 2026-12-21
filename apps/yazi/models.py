"""A Yazı: the copy the Yönetici writes, and the copy the site shows."""

from django.contrib.postgres.fields import ArrayField
from django.db import models


class Content(models.Model):
    """What is written, and published as a whole."""

    title = models.CharField(max_length=200)
    summary = models.TextField(blank=True)
    # Markdown.
    body = models.TextField(blank=True)
    # The /media/ path of an uploaded picture.
    cover_image = models.CharField(max_length=500, blank=True)
    source_url = models.CharField(max_length=1000, blank=True)
    # Linked Kods. Not tied to a Cetvel Sürümü, so no foreign key to a node.
    codes = ArrayField(models.CharField(max_length=12), default=list, blank=True)

    class Meta:
        abstract = True


class Yazi(Content):
    """The working copy. Saving it changes nothing that the public reads."""

    # Fixed from the first publication on, unpublishing included.
    slug = models.SlugField(max_length=220, unique=True)
    # The first publication.
    published_at = models.DateTimeField(null=True, blank=True)
    # When what the public reads last changed, after the first publication.
    updated_at = models.DateTimeField(null=True, blank=True)
    saved_at = models.DateTimeField(auto_now=True)
    # The Resmî Gazete issue a suggestion came from; null for a Yazı written by hand.
    gazette_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-saved_at", "-id"]

    def __str__(self):
        return self.title


class GazetteLink(models.Model):
    """A Resmî Gazete link that has become a suggestion, once and for all.

    Not tied to the Yazı: deleting the suggestion must not let it come back.
    """

    url = models.CharField(max_length=1000, unique=True)
    seen_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.url


class PublishedYazi(Content):
    """What the public reads. The row exists while the Yazı is published."""

    yazi = models.OneToOneField(
        Yazi,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="published",
    )

    def __str__(self):
        return self.title


# What publishing copies.
CONTENT_FIELDS = ("title", "summary", "body", "cover_image", "source_url", "codes")
