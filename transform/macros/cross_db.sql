{#
    Small cross-database helpers for the few things dbt's own
    cross-database macros (dbt.dateadd, dbt.datediff, dbt.date_part)
    don't cover. The default__ versions render exactly the Postgres SQL
    the models used before SQL Server was added, so Postgres results
    don't change; the sqlserver__ versions are the T-SQL equivalents.
    See ADR 0013.
#}

{# ISO 8601 year: the year a date's ISO week belongs to, so 2021-01-03
   is in ISO year 2020. T-SQL has datepart(iso_week) but no ISO year. #}
{% macro iso_year(date_expr) -%}
    {{ return(adapter.dispatch('iso_year', 'scotland_ae')(date_expr)) }}
{%- endmacro %}

{% macro default__iso_year(date_expr) -%}
    cast(extract(isoyear from {{ date_expr }}) as int)
{%- endmacro %}

{# The Thursday of a date's ISO week always falls in its ISO year.
   (datepart(weekday) + @@datefirst - 2) % 7 is 0 for Monday through 6
   for Sunday, whatever the session's DATEFIRST setting is. #}
{% macro sqlserver__iso_year(date_expr) -%}
    year(dateadd(day, 3 - ((datepart(weekday, {{ date_expr }}) + @@datefirst - 2) % 7), {{ date_expr }}))
{%- endmacro %}

{% macro iso_week(date_expr) -%}
    {{ return(adapter.dispatch('iso_week', 'scotland_ae')(date_expr)) }}
{%- endmacro %}

{% macro default__iso_week(date_expr) -%}
    cast(extract(week from {{ date_expr }}) as int)
{%- endmacro %}

{% macro sqlserver__iso_week(date_expr) -%}
    datepart(iso_week, {{ date_expr }})
{%- endmacro %}

{# A predicate as a column. T-SQL has no boolean type, so it becomes a
   bit, keeping null where the predicate itself is unknown. #}
{% macro as_boolean(predicate) -%}
    {{ return(adapter.dispatch('as_boolean', 'scotland_ae')(predicate)) }}
{%- endmacro %}

{% macro default__as_boolean(predicate) -%}
    {{ predicate }}
{%- endmacro %}

{% macro sqlserver__as_boolean(predicate) -%}
    cast(case when {{ predicate }} then 1 when not ({{ predicate }}) then 0 end as bit)
{%- endmacro %}

{# Elapsed seconds between two timestamps, keeping fractions of a
   second. dbt.datediff truncates to whole units on both databases. #}
{% macro seconds_between(start_expr, end_expr) -%}
    {{ return(adapter.dispatch('seconds_between', 'scotland_ae')(start_expr, end_expr)) }}
{%- endmacro %}

{% macro default__seconds_between(start_expr, end_expr) -%}
    extract(epoch from ({{ end_expr }} - {{ start_expr }}))
{%- endmacro %}

{% macro sqlserver__seconds_between(start_expr, end_expr) -%}
    datediff_big(microsecond, {{ start_expr }}, {{ end_expr }}) / 1000000.0
{%- endmacro %}

{# Current date plus a number of years, as a date. T-SQL 2022 has no
   current_date. #}
{% macro years_from_today(years) -%}
    {{ return(adapter.dispatch('years_from_today', 'scotland_ae')(years)) }}
{%- endmacro %}

{% macro default__years_from_today(years) -%}
    cast(current_date as date) + interval '{{ years }} years'
{%- endmacro %}

{% macro sqlserver__years_from_today(years) -%}
    dateadd(year, {{ years }}, cast(getdate() as date))
{%- endmacro %}

{# The current moment with its time zone, comparable to the timestamptz
   (datetimeoffset on SQL Server) audit columns. #}
{% macro now_with_time_zone() -%}
    {{ return(adapter.dispatch('now_with_time_zone', 'scotland_ae')()) }}
{%- endmacro %}

{% macro default__now_with_time_zone() -%}
    now()
{%- endmacro %}

{% macro sqlserver__now_with_time_zone() -%}
    sysdatetimeoffset()
{%- endmacro %}

{# Month, quarter or year of a date. Postgres keeps extract(); T-SQL
   uses datepart(), which takes the part as a bare keyword. #}
{% macro calendar_part(part, date_expr) -%}
    {{ return(adapter.dispatch('calendar_part', 'scotland_ae')(part, date_expr)) }}
{%- endmacro %}

{% macro default__calendar_part(part, date_expr) -%}
    extract({{ part }} from {{ date_expr }})
{%- endmacro %}

{% macro sqlserver__calendar_part(part, date_expr) -%}
    datepart({{ part }}, {{ date_expr }})
{%- endmacro %}
