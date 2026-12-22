-- 직접 만든 요약과 한 행도 다르지 않아야 한다
{% set cols = 'game_date, game_pk, pitcher, team, is_starter, pitches, batters' %}
(SELECT {{ cols }} FROM {{ ref('pitcher_games') }} EXCEPT ALL SELECT {{ cols }} FROM {{ source('mart', 'pitcher_games') }})
UNION ALL
(SELECT {{ cols }} FROM {{ source('mart', 'pitcher_games') }} EXCEPT ALL SELECT {{ cols }} FROM {{ ref('pitcher_games') }})
