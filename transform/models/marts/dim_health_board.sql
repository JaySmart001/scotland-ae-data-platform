-- Grain: one row per board (Type 1 - current values only; SCD Type 2,
-- rebuilding history from this lookup's own 2014/2019 code columns, is
-- a version 2 upgrade - ae_weekly itself never carries a pre-2019 code,
-- confirmed by exploration, so this history is purely about the board
-- dimension's own past, not about making the fact join correctly).
-- Only current (non-superseded) codes: hb_date_archived is null.
select
    {{ dbt_utils.generate_surrogate_key(['hb']) }} as board_key,
    hb as board_code,
    hb_name as board_name,
    country
from {{ ref('stg_health_board') }}
where hb_date_archived is null
