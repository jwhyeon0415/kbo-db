{# 만들 날짜의 범위. 처음이면 전부, start/end를 주면 그 기간, 아니면 아직 없는 날짜부터 #}
{% macro days(column) %}
  {%- if var('start') -%}
    {{ column }} BETWEEN '{{ var("start") }}' AND '{{ var("end") or var("start") }}'
  {%- elif is_incremental() -%}
    {{ column }} > (SELECT COALESCE(max(game_date), '-infinity') FROM {{ this }})
  {%- else -%}
    true
  {%- endif -%}
{% endmacro %}

{# 스윙과 헛스윙으로 세는 투구 결과 #}
{% macro swings() %}('swinging_strike', 'swinging_strike_blocked', 'foul', 'foul_tip', 'hit_into_play', 'foul_bunt', 'missed_bunt', 'bunt_foul_tip'){% endmacro %}
{% macro whiffs() %}('swinging_strike', 'swinging_strike_blocked', 'missed_bunt'){% endmacro %}
