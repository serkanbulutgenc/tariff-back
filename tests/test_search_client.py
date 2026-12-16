def test_elasticsearch_is_reachable_and_has_turkish_analyzer(es):
    response = es.indices.analyze(analyzer="turkish", text="Atlar")

    assert [token["token"] for token in response["tokens"]] == ["at"]
