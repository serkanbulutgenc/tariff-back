from django.conf import settings
from elasticsearch import Elasticsearch


def get_client(**options) -> Elasticsearch:
    return Elasticsearch(settings.ELASTICSEARCH_URL, **options)
