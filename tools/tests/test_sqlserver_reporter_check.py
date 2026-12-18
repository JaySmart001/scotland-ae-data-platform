from __future__ import annotations

from tools.sqlserver_reporter_check import check

OBJECTS = [
    ("audit", "pipeline_runs", "U"),
    ("marts", "fct_ed_weekly", "U"),
    ("marts", "mart_rates", "U"),
    ("raw", "ae_weekly", "U"),
    ("staging", "stg_ae_weekly", "V"),
]
MARTS = [o for o in OBJECTS if o[0] == "marts"]
DENIED = "('42000', '[42000] The SELECT permission was denied on the object (229)')"


def least_privilege(sql: str) -> str | None:
    if sql.startswith("select") and "[marts]" in sql:
        return None
    return DENIED


def test_passes_when_reporter_reads_marts_only() -> None:
    assert check(OBJECTS, MARTS, least_privilege) == []


def test_fails_when_reporter_can_read_raw() -> None:
    def probe(sql: str) -> str | None:
        return None if "[raw]" in sql else least_privilege(sql)

    problems = check(OBJECTS, MARTS, probe)
    assert problems == ["reporter can read raw.ae_weekly"]


def test_fails_when_reporter_cannot_read_a_mart() -> None:
    def probe(sql: str) -> str | None:
        return DENIED if "[mart_rates]" in sql else least_privilege(sql)

    assert any("can't read marts.mart_rates" in p for p in check(OBJECTS, MARTS, probe))


def test_fails_on_a_view_in_marts() -> None:
    objects = [*OBJECTS, ("marts", "v_raw", "V")]
    visible = [o for o in objects if o[0] == "marts"]
    assert any("marts.v_raw is a view" in p for p in check(objects, visible, least_privilege))


def test_fails_when_reporter_can_write() -> None:
    def probe(sql: str) -> str | None:
        return None if sql.startswith("delete") else least_privilege(sql)

    assert any("can delete from marts" in p for p in check(OBJECTS, MARTS, probe))


def test_fails_when_metadata_shows_more_than_marts() -> None:
    problems = check(OBJECTS, [*MARTS, ("raw", "ae_weekly", "U")], least_privilege)
    assert any("metadata view differs" in p for p in problems)


def test_refuses_to_pass_on_an_empty_database() -> None:
    problems = check(MARTS, MARTS, least_privilege)
    assert "nothing in raw: build and copy first, or this check proves nothing" in problems
