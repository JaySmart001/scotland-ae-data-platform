"""Integration tests against a real Postgres (testcontainers), proving
the headline claim of the whole project: the load is idempotent.

Schemas, roles and grants are bootstrapped with the same SQL
infra/postgres/init/ uses in Docker Compose (minus the shell templating,
since there's no docker-entrypoint-initdb.d here), so these tests run
against the same privilege model as production, not a superuser
shortcut.
"""

from __future__ import annotations

import copy
from collections.abc import Generator
from datetime import datetime
from pathlib import Path

import psycopg
import pytest
import responses
from ae_pipeline import audit
from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection
from ae_pipeline.ingest import ingest_source
from ae_pipeline.load import load_batch
from ae_pipeline.migrate import run_migrations
from ae_pipeline.sources import AE_WEEKLY, POPULATION
from ae_pipeline.validate import validate_batch
from psycopg import sql
from testcontainers.community.postgres import PostgresContainer

from .conftest import FIXTURES_DIR, load_csv_fixture

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
INIT_DIR = REPO_ROOT / "infra" / "postgres" / "init"
ROLE_PASSWORD = "test-password"
SOURCE_LAST_MODIFIED = datetime.fromisoformat("2026-12-08T09:44:32.163363")
RESOURCE_SHOW_URL = "https://www.opendata.nhs.scot/api/3/action/resource_show"
CSV_DOWNLOAD_URL = "https://www.opendata.nhs.scot/dataset/.../download/weekly_ae_activity.csv"


@pytest.fixture(scope="module")
def pg_settings() -> Generator[Settings, None, None]:
    # Explicit username/password/dbname, not PostgresContainer's own
    # defaults: it falls back to os.environ.get("POSTGRES_PASSWORD", "test")
    # - the same env var name this project's own Settings/docker-compose
    # use for the real warehouse's superuser password, for an entirely
    # unrelated throwaway test container. A real CI run surfaced this:
    # the workflow sets POSTGRES_PASSWORD at job level (for the
    # docker-compose Postgres steps), and while the secret backing it is
    # still unset, that resolves to an empty string, not an absent
    # variable - os.environ.get only returns its default for a key
    # that's missing entirely, not one that's merely empty. The official
    # postgres image then correctly refuses to start with an empty
    # superuser password, which looked exactly like a container crash
    # with no settings-related explanation anywhere in sight. Passing
    # these explicitly removes the dependency on whatever this process's
    # ambient environment happens to contain under the same name.
    with PostgresContainer("postgres:16", username="test", password="test", dbname="test") as postgres:
        superuser_conn = psycopg.connect(
            host=postgres.get_container_host_ip(),
            port=postgres.get_exposed_port(5432),
            dbname=postgres.dbname,
            user=postgres.username,
            password=postgres.password,
            autocommit=True,
        )
        with superuser_conn.cursor() as cur:
            cur.execute((INIT_DIR / "01_schemas.sql").read_text())
            cur.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'loader') THEN
                        CREATE ROLE loader LOGIN;
                    END IF;
                    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'transformer') THEN
                        CREATE ROLE transformer LOGIN;
                    END IF;
                    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reporter') THEN
                        CREATE ROLE reporter LOGIN;
                    END IF;
                END
                $$;
                """
            )
            # ALTER ROLE ... WITH PASSWORD doesn't accept a bind parameter
            # (Postgres parses the password as a literal, not an
            # expression) - sql.Literal builds a properly-quoted literal
            # instead of raw string interpolation.
            cur.execute(sql.SQL("ALTER ROLE loader WITH PASSWORD {}").format(sql.Literal(ROLE_PASSWORD)))
            cur.execute(sql.SQL("ALTER ROLE transformer WITH PASSWORD {}").format(sql.Literal(ROLE_PASSWORD)))
            cur.execute((INIT_DIR / "03_grants.sql").read_text())
        superuser_conn.close()

        settings = Settings(
            postgres_host=postgres.get_container_host_ip(),
            postgres_port=int(postgres.get_exposed_port(5432)),
            postgres_db=postgres.dbname,
            loader_password=ROLE_PASSWORD,
        )
        run_migrations(settings)
        yield settings


@pytest.fixture
def clean_db(pg_settings: Settings) -> Settings:
    with loader_connection(pg_settings) as conn, conn.cursor() as cur:
        cur.execute(
            "TRUNCATE raw.ae_weekly, raw.ae_sites, raw.health_board, raw.population, raw.rejected_rows"
        )
        cur.execute("TRUNCATE audit.pipeline_runs")
        conn.commit()
    return pg_settings


def test_second_identical_run_inserts_and_updates_nothing(clean_db: Settings) -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")
    result = validate_batch(rows, AE_WEEKLY.model)

    with loader_connection(clean_db) as conn:
        first = load_batch(conn, AE_WEEKLY, result, "batch-1", "resource-x", SOURCE_LAST_MODIFIED)
        conn.commit()
    with loader_connection(clean_db) as conn:
        second = load_batch(conn, AE_WEEKLY, result, "batch-2", "resource-x", SOURCE_LAST_MODIFIED)
        conn.commit()

    assert first.inserted == 4  # the 4 clean rows; the G405H pair is quarantined, not loaded
    assert second.inserted == 0
    assert second.updated == 0
    assert second.unchanged == 4

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4  # still 4 - the second run did not duplicate anything


def test_changing_one_row_updates_exactly_one_and_moves_its_updated_at(clean_db: Settings) -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")
    result = validate_batch(rows, AE_WEEKLY.model)

    with loader_connection(clean_db) as conn:
        load_batch(conn, AE_WEEKLY, result, "batch-1", "resource-x", SOURCE_LAST_MODIFIED)
        conn.commit()

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT _ingested_at, _updated_at FROM raw.ae_weekly "
            "WHERE treatment_location = 'A210H' AND attendance_category = 'Unplanned'"
        )
        row = cur.fetchone()
        assert row is not None
        original_ingested_at, original_updated_at = row

    revised_rows = copy.deepcopy(rows)
    for revised_row in revised_rows:
        if revised_row["TreatmentLocation"] == "A210H" and revised_row["AttendanceCategory"] == "Unplanned":
            revised_row["NumberOfAttendancesEpisode"] = "999"
    revised_result = validate_batch(revised_rows, AE_WEEKLY.model)

    with loader_connection(clean_db) as conn:
        second = load_batch(conn, AE_WEEKLY, revised_result, "batch-2", "resource-x", SOURCE_LAST_MODIFIED)
        conn.commit()

    assert second.inserted == 0
    assert second.updated == 1
    assert second.unchanged == 3

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT number_of_attendances, _ingested_at, _updated_at FROM raw.ae_weekly "
            "WHERE treatment_location = 'A210H' AND attendance_category = 'Unplanned'"
        )
        row = cur.fetchone()
        assert row is not None
        number_of_attendances, new_ingested_at, new_updated_at = row
        assert number_of_attendances == 999
        assert new_updated_at > original_updated_at
        # A revision must never reset _ingested_at - that would make the
        # freshness check ("new data arrived") mean something different.
        assert new_ingested_at == original_ingested_at

        cur.execute(
            "SELECT _updated_at FROM raw.ae_weekly "
            "WHERE treatment_location = 'A111H' AND attendance_category = 'Unplanned'"
        )
        untouched_row = cur.fetchone()
        assert untouched_row is not None
        assert untouched_row[0] == original_updated_at


def test_g405h_rows_land_in_rejected_rows(clean_db: Settings) -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")
    result = validate_batch(rows, AE_WEEKLY.model)

    with loader_connection(clean_db) as conn:
        load_batch(conn, AE_WEEKLY, result, "batch-1", "resource-x", SOURCE_LAST_MODIFIED)
        conn.commit()

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT reason, raw_row->>'TreatmentLocation' FROM raw.rejected_rows ORDER BY row_number")
        rejected = cur.fetchall()

    assert len(rejected) == 5  # 4 G405H duplicates + 1 bad date
    g405h_rejections = [r for r in rejected if r[1] == "G405H"]
    assert len(g405h_rejections) == 4
    assert all(reason == "duplicate_natural_key" for reason, _ in g405h_rejections)


def test_a_failed_load_leaves_raw_unchanged_and_audit_shows_failed(
    clean_db: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")
    result = validate_batch(rows, AE_WEEKLY.model)

    run_id = audit.start_run(clean_db, "ae_weekly", "batch-fail")

    class _DeliberateFailure(Exception):
        pass

    try:
        with loader_connection(clean_db) as conn:
            # The real load_batch runs first - it writes to the temp
            # table and issues the upsert within this transaction -
            # then this raises before the caller can commit, so psycopg's
            # connection context manager rolls back on the way out.
            load_batch(conn, AE_WEEKLY, result, "batch-fail", "resource-x", SOURCE_LAST_MODIFIED)
            raise _DeliberateFailure("simulated failure after the load but before commit")
    except _DeliberateFailure as exc:
        audit.fail_run(clean_db, run_id, str(exc))

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 0  # the rolled-back load left nothing behind

        cur.execute("SELECT count(*) FROM raw.rejected_rows")
        rejected_row = cur.fetchone()
        assert rejected_row is not None
        assert rejected_row[0] == 0  # rejected_rows is written in the same transaction, also rolled back

        cur.execute("SELECT status, error_message FROM audit.pipeline_runs WHERE id = %s", (run_id,))
        audit_row = cur.fetchone()
        assert audit_row is not None
        status, error_message = audit_row
        assert status == "failed"
        assert "simulated failure" in error_message


@responses.activate
def test_ingest_source_runs_the_full_flow_end_to_end(clean_db: Settings, tmp_path: Path) -> None:
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-08T09:44:32.163363"},
        },
    )
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())

    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4

        cur.execute("SELECT count(*) FROM raw.rejected_rows")
        rejected_row = cur.fetchone()
        assert rejected_row is not None
        assert rejected_row[0] == 5

        cur.execute(
            "SELECT status, rows_extracted, rows_loaded, rows_rejected FROM audit.pipeline_runs "
            "WHERE source = 'ae_weekly' ORDER BY id DESC LIMIT 1"
        )
        audit_row = cur.fetchone()
        assert audit_row is not None
        assert audit_row == ("succeeded", 9, 4, 5)

    assert (tmp_path / "ae_weekly" / datetime.now().date().isoformat()).exists()


@responses.activate
def test_ingest_source_skips_when_resource_is_unchanged(clean_db: Settings, tmp_path: Path) -> None:
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-08T09:44:32.163363"},
        },
    )
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())

    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)
    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)  # same last_modified again

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4  # unchanged by the second, skipped run

        cur.execute("SELECT status FROM audit.pipeline_runs WHERE source = 'ae_weekly' ORDER BY id")
        statuses = [r[0] for r in cur.fetchall()]
        assert statuses == ["succeeded", "skipped"]


@responses.activate
def test_unchanged_data_with_a_newer_last_modified_reloads_once_then_skips(
    clean_db: Settings, tmp_path: Path
) -> None:
    # The watermark (audit.pipeline_runs.source_last_modified) has to
    # move even when no row's own data changes, or PHS republishing a
    # resource with a newer last_modified but identical content would
    # look "newer than what we have" forever - reloading (and finding
    # nothing to insert or update) on every single future run, never
    # skipping again. Three runs: a real load, then the same data under
    # a newer last_modified (must reload, not skip, and must find
    # nothing to insert or update), then that same newer last_modified
    # again (must now skip).
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-08T09:44:32.163363"},
        },
    )
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-09T10:00:00.000000"},
        },
    )
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-09T10:00:00.000000"},
        },
    )
    # Same fixture body for all three requests - the data never changes,
    # only the last_modified timestamp CKAN reports for it.
    for _ in range(3):
        responses.add(
            responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text()
        )

    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)
    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)  # newer last_modified, same data
    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)  # same last_modified as run 2

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4  # never duplicated across the three runs

        cur.execute(
            "SELECT status, rows_inserted, rows_revised, rows_unchanged FROM audit.pipeline_runs "
            "WHERE source = 'ae_weekly' ORDER BY id"
        )
        rows = cur.fetchall()
        assert [r[0] for r in rows] == ["succeeded", "succeeded", "skipped"]
        # Run 2: reloaded (not skipped) because the watermark moved to
        # 12-09, but found nothing to insert or update, since the data
        # itself is identical to run 1's.
        assert rows[1][1:] == (0, 0, 4)


@responses.activate
def test_a_failed_run_with_a_newer_last_modified_does_not_advance_the_watermark(
    clean_db: Settings, tmp_path: Path
) -> None:
    # Distinct from test_a_failed_run_followed_by_an_unchanged_source_
    # still_loads below, which uses the *same* last_modified for the
    # failed attempt and its retry. This uses a *newer* one for the
    # failed attempt, to prove the watermark itself - not just the
    # retry - doesn't move past a run that never committed.
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-08T09:44:32.163363"},
        },
    )
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-09T10:00:00.000000"},
        },
    )
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-09T10:00:00.000000"},
        },
    )
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())
    responses.add(
        responses.GET,
        CSV_DOWNLOAD_URL,
        body=(FIXTURES_DIR / "ae_weekly_missing_column.csv").read_text(),
    )
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())

    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)  # succeeds, watermark = 12-08

    try:
        ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)  # 12-09, schema drift -> fails
        raise AssertionError("expected the second attempt to fail on schema drift")
    except Exception:
        pass

    # If the failed run's 12-09 had become the watermark, this would see
    # "12-09 <= 12-09" and skip instead of retrying.
    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM audit.pipeline_runs WHERE source = 'ae_weekly' ORDER BY id")
        statuses = [r[0] for r in cur.fetchall()]
        assert statuses == ["succeeded", "failed", "succeeded"]

        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4  # the retry actually loaded


@responses.activate
def test_a_run_stuck_in_running_does_not_advance_the_watermark(clean_db: Settings, tmp_path: Path) -> None:
    # Simulates a process killed outright (SIGKILL, the container
    # stopped, the host losing power) - no exception is ever raised
    # inside this package, so fail_run never runs either. audit.start_run
    # on its own is exactly that: a row that reaches 'running' and goes
    # no further, the same state a real crash would leave behind.
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-09T10:00:00.000000"},
        },
    )
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())

    audit.start_run(clean_db, "ae_weekly", "batch-stuck-running")

    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM audit.pipeline_runs WHERE source = 'ae_weekly' ORDER BY id")
        statuses = [r[0] for r in cur.fetchall()]
        # The stuck 'running' row is left exactly as it was - this
        # package never revisits a run it didn't start - and the next
        # run still loaded for real, rather than treating the stuck
        # row's (absent) watermark as already-processed and skipping.
        assert statuses == ["running", "succeeded"]

        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4


@responses.activate
def test_a_failed_run_followed_by_an_unchanged_source_still_loads(clean_db: Settings, tmp_path: Path) -> None:
    # The skip check reads the watermark from audit.pipeline_runs (see
    # audit.latest_watermark), filtered to succeeded/skipped only - a
    # failed run is excluded by that filter, never by this test's
    # choice of last_modified. This proves the practical case: a failed
    # run, retried with the *same* last_modified it already saw, must
    # not look like it's already been processed and skip forever.
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-08T09:44:32.163363"},
        },
    )
    # First attempt: missing a required column -> SchemaDriftError before
    # anything commits.
    responses.add(
        responses.GET,
        CSV_DOWNLOAD_URL,
        body=(FIXTURES_DIR / "ae_weekly_missing_column.csv").read_text(),
    )
    # Second attempt, same last_modified as the failed run: the real,
    # valid fixture.
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())

    try:
        ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)
        raise AssertionError("expected the first attempt to fail on schema drift")
    except Exception:
        pass

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 0  # nothing committed from the failed attempt

    ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 4  # the retry actually loaded, rather than being skipped

        cur.execute("SELECT status FROM audit.pipeline_runs WHERE source = 'ae_weekly' ORDER BY id")
        statuses = [r[0] for r in cur.fetchall()]
        assert statuses == ["failed", "succeeded"]


@responses.activate
def test_reconciliation_error_rolls_back_and_marks_the_run_failed(
    clean_db: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ae_pipeline.ingest as ingest_module
    import ae_pipeline.load as load_module

    real_load_batch = load_module.load_batch

    def _lying_load_batch(*args: object, **kwargs: object) -> object:
        # Run the real load (so it actually writes within this
        # transaction), then misreport the counts, forcing extracted !=
        # loaded + rejected. This must roll back, not just warn.
        result = real_load_batch(*args, **kwargs)  # type: ignore[arg-type]
        result.unchanged += 1000
        return result

    monkeypatch.setattr(load_module, "load_batch", _lying_load_batch)

    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={
            "success": True,
            "result": {"url": CSV_DOWNLOAD_URL, "last_modified": "2026-12-08T09:44:32.163363"},
        },
    )
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body=(FIXTURES_DIR / "ae_weekly_sample.csv").read_text())

    try:
        ingest_source("ae_weekly", settings=clean_db, landing_dir=tmp_path)
        raise AssertionError("expected ReconciliationError")
    except ingest_module.ReconciliationError:
        pass

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_weekly")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 0  # the misreported load rolled back, nothing committed

        cur.execute("SELECT status, error_message FROM audit.pipeline_runs WHERE source = 'ae_weekly'")
        audit_row = cur.fetchone()
        assert audit_row is not None
        status, error_message = audit_row
        assert status == "failed"
        assert "extracted" in error_message


@responses.activate
def test_ingest_source_handles_a_json_lookup_source(clean_db: Settings, tmp_path: Path) -> None:
    # ae_sites is a JSON (datastore_search_all) source, not CSV - this
    # exercises the other branch of _extract_rows, which the ae_weekly
    # tests above never touch.
    ae_sites_url = "https://www.opendata.nhs.scot/dataset/.../download/ae_sites.csv"
    responses.add(
        responses.GET,
        RESOURCE_SHOW_URL,
        json={"success": True, "result": {"url": ae_sites_url, "last_modified": "2025-09-10T08:18:46.49"}},
    )
    responses.add(
        responses.GET,
        "https://www.opendata.nhs.scot/api/3/action/datastore_search",
        json={
            "success": True,
            "result": {
                "total": 1,
                "records": [
                    {
                        "_id": 1,
                        "HB": "S08000031",
                        "TreatmentLocationName": "Queen Elizabeth University Hospital",
                        "TreatmentLocationCode": "G405H",
                        "TreatmentLocationPostcode": "G51 4TF",
                        "CurrentDepartmentType": "Type 1",
                        "FileType": "Episode",
                        "Comments": "None",
                        "Status": "Open",
                    }
                ],
            },
        },
    )

    ingest_source("ae_sites", settings=clean_db, landing_dir=tmp_path)

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.ae_sites")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 1

        # No rejected rows for this batch - exercises _write_rejected_rows's
        # early return, which the ae_weekly tests (always 5 rejects) never do.
        cur.execute("SELECT count(*) FROM raw.rejected_rows")
        rejected_row = cur.fetchone()
        assert rejected_row is not None
        assert rejected_row[0] == 0


def test_load_batch_handles_populations_age_breakdown_extra_column(clean_db: Settings) -> None:
    # POPULATION is the one source with extra_columns (ADR 0007's
    # age_breakdown JSONB) - the other load tests all use AE_WEEKLY,
    # which has none, so this is the only test that exercises that
    # branch of load_batch.
    record_dict = {"Year": 2026, "HB": "S92000003", "HBQF": "d", "Sex": "All", "SexQF": "d", "AllAges": 100}
    record_dict.update({f"Age{i}": 1 for i in range(90)})
    record_dict["Age90plus"] = 1
    result = validate_batch([record_dict], POPULATION.model)
    assert result.loaded_count == 1

    with loader_connection(clean_db) as conn:
        load_result = load_batch(conn, POPULATION, result, "batch-1", "resource-x", SOURCE_LAST_MODIFIED)
        conn.commit()

    assert load_result.inserted == 1

    with loader_connection(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT age_breakdown->>'Age0', age_breakdown->>'Age90plus' FROM raw.population")
        row = cur.fetchone()
        assert row is not None
        assert row == ("1", "1")


def test_run_migrations_is_idempotent(pg_settings: Settings) -> None:
    # pg_settings already applied every migration once, in its own
    # fixture setup - calling it again must apply nothing, exercising
    # the "already applied, skip" branch for every migration file.
    applied_again = run_migrations(pg_settings)

    assert applied_again == []


def test_advisory_lock_is_per_source_and_blocks_until_released(clean_db: Settings) -> None:
    # load_batch's first statement is exactly
    # "SELECT pg_advisory_xact_lock(hashtext(%s))" keyed on source.name
    # (see load.py). Reproducing that same expression against two
    # separate sessions, with pg_try_advisory_xact_lock's non-blocking
    # variant, proves two things deterministically (no sleeps, no
    # thread-timing races): a second session for the *same* source is
    # blocked while the first holds the lock, a session for a
    # *different* source is never blocked, and releasing the first
    # (by ending its transaction) frees the second to proceed.
    with loader_connection(clean_db) as conn_a, loader_connection(clean_db) as conn_b:
        with conn_a.cursor() as cur_a:
            cur_a.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("ae_weekly",))

        with conn_b.cursor() as cur_b:
            cur_b.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", ("ae_weekly",))
            row = cur_b.fetchone()
            assert row is not None
            assert row[0] is False  # blocked: conn_a still holds it

            cur_b.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", ("ae_sites",))
            row = cur_b.fetchone()
            assert row is not None
            assert row[0] is True  # different source, different lock key, never blocked
            conn_b.commit()  # release ae_sites' lock before reusing conn_b below

        conn_a.commit()  # releases the ae_weekly lock conn_a held

        with conn_b.cursor() as cur_b:
            cur_b.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", ("ae_weekly",))
            row = cur_b.fetchone()
            assert row is not None
            assert row[0] is True  # conn_a released it, so conn_b can now take it
