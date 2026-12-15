{#
    Percentages are non-additive - never store one, always compute it at
    query time from the (additive) counts it's derived from. This macro
    is that computation, guarding the division by zero a site-week with
    zero attendances would otherwise cause.
#}
{% macro safe_percentage(numerator, denominator) -%}
    case
        when {{ denominator }} = 0 then null
        else round(100.0 * {{ numerator }} / {{ denominator }}, 1)
    end
{%- endmacro %}
