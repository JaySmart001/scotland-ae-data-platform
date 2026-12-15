{#
    dbt's default generate_schema_name concatenates target.schema with a
    model's custom schema (e.g. "staging_marts"), and tries to CREATE
    SCHEMA for whatever that combination is. transformer only has
    USAGE/CREATE on the six schemas infra/postgres/init/01_schemas.sql
    already created - it has no permission to create an arbitrary
    concatenated name, so an unoverridden build fails with "permission
    denied" the first time any model sets a custom schema.

    This override uses the custom schema name exactly - staging,
    intermediate or marts - with no target-schema prefix.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
