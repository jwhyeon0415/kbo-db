-- 직접 만든 요약과 한 행도 다르지 않아야 한다
{% set cols = 'game_date, pitcher, stand, pitch_type, balls, strikes, pitches, swings, whiffs, speed_n, round(speed_sum::numeric, 6)' %}
(SELECT {{ cols }} FROM {{ ref('pitch_counts') }} EXCEPT ALL SELECT {{ cols }} FROM {{ source('mart', 'pitch_counts') }})
UNION ALL
(SELECT {{ cols }} FROM {{ source('mart', 'pitch_counts') }} EXCEPT ALL SELECT {{ cols }} FROM {{ ref('pitch_counts') }})
