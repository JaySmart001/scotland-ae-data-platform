"""The one Dagster resource this code location needs: a dbt CLI wrapper
over transform/. It authenticates as transformer (profiles.yml reads
TRANSFORMER_PASSWORD from the environment, the same as `make dbt-build`),
never the superuser and never loader - dbt only ever reads raw/audit and
writes staging/intermediate/marts/snapshots.
"""

from __future__ import annotations

from dagster_dbt import DbtCliResource

from dagster_project.assets import dbt_project

dbt_resource = DbtCliResource(project_dir=dbt_project)
