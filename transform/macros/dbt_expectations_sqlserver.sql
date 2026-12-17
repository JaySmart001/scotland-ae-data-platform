{#
    T-SQL version of dbt_expectations' expression_is_true, which every
    expect_column_values_to_be_between test is built on. The package
    selects the predicate itself as a column ("(x >= 0) as expression")
    and filters on "expression = true", and T-SQL has no boolean type to
    hold it. This keeps the same meaning with a bit instead: 1 where the
    predicate holds, 0 where it fails, null where it's unknown, so a null
    value is still not counted as a failure, the same as on Postgres.

    dbt_project.yml's dispatch config makes dbt look here before the
    package, for SQL Server only: there is no default__ version in this
    project, so Postgres keeps the package's own SQL. tsql-utils, the
    package that used to provide shims like this, is archived. See ADR 0013.
#}
{% macro sqlserver__expression_is_true(model, expression, test_condition, group_by_columns, row_condition) -%}
    {%- if test_condition | trim != "= true" -%}
        {{ exceptions.raise_compiler_error(
            "sqlserver__expression_is_true only supports test_condition '= true', got '" ~ test_condition ~ "'"
        ) }}
    {%- endif %}
with grouped_expression as (
    select
        {% if group_by_columns %}
        {% for group_by_column in group_by_columns -%}
        {{ group_by_column }} as col_{{ loop.index }},
        {% endfor -%}
        {% endif %}
        case when ({{ expression }}) then 1 when not ({{ expression }}) then 0 end as expression
    from {{ model }}
    {%- if row_condition %}
    where
        {{ row_condition }}
    {% endif %}
    {% if group_by_columns %}
    group by
    {% for group_by_column in group_by_columns -%}
        {{ group_by_column }}{% if not loop.last %},{% endif %}
    {% endfor %}
    {% endif %}
),

validation_errors as (
    select *
    from grouped_expression
    where expression = 0
)

select *
from validation_errors
{%- endmacro %}
