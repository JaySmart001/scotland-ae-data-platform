""".env.example, and the .env that make env writes from it, load cleanly into a shell."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def source(env_file: Path) -> tuple[str, str]:
    """Loads the file with `set -a; . file` in sh and returns (stderr, METABASE_SITE_NAME)."""
    result = subprocess.run(
        ["sh", "-c", 'set -a; . "$1"; printf %s "$METABASE_SITE_NAME"', "sh", str(env_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stderr, result.stdout


@pytest.fixture
def generated_env(tmp_path: Path) -> Path:
    shutil.copy(REPO / ".env.example", tmp_path / ".env.example")
    subprocess.run(
        ["make", "-s", "-f", str(REPO / "Makefile"), "env"], cwd=tmp_path, check=True, capture_output=True
    )
    return tmp_path / ".env"


def test_env_example_sources_without_errors() -> None:
    assert source(REPO / ".env.example") == ("", "Scotland A&E Data Platform")


def test_generated_env_sources_without_errors(generated_env: Path) -> None:
    assert source(generated_env) == ("", "Scotland A&E Data Platform")
