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
from ae_pipeline.sources import AE_WEEKLY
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
    with PostgresContainer("postgres:16") as postgres:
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
        cur.execute("TRUNCATE raw.ae_weekly, raw.rejected_rows")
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
            "SELECT _updated_at FROM raw.ae_weekly "
            "WHERE treatment_location = 'A210H' AND attendance_category = 'Unplanned'"
        )
        row = cur.fetchone()
        assert row is not None
        original_updated_at = row[0]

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
            "SELECT number_of_attendances, _updated_at FROM raw.ae_weekly "
            "WHERE treatment_location = 'A210H' AND attendance_category = 'Unplanned'"
        )
        row = cur.fetchone()
        assert row is not None
        number_of_attendances, new_updated_at = row
        assert number_of_attendances == 999
        assert new_updated_at > original_updated_at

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
            # The real load_batch runs first - it genuinely writes to the
            # temp table and issues the upsert within this transaction -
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
