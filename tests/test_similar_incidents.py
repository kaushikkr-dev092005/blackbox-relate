from blackbox import queries


def test_failures_recorded_by_the_gateway_link_to_synthetic_incidents(gw):
    run = gw.record_test_run("investigator")
    assert run["failed"] == 4
    links = gw.read_cypher(
        "MATCH (tf:TestFailure)-[s:SIMILAR_TO]->(h:HistoricalIncident) RETURN tf.id AS tf, h.id AS h, s.score AS score, "
        "s.seq AS seq")["rows"]
    assert links and all(r["seq"] == run["seq"] and r["score"] >= queries.MIN_SIMILARITY for r in links)
    assert {r["h"] for r in links} <= {"INC-001", "INC-002", "INC-003", "INC-004"}


def test_similar_incidents_tool_matches_by_text(gw):
    out = gw.similar_incidents("FileNotFoundError: No such file or directory: out/report.csv", 1)
    assert out["incidents"][0]["id"] == "INC-005" and out["incidents"][0]["synthetic"] is True