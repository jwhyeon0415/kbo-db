# Data Contract: Portable Pitch-Tracking Vendor ("Vendor B")

This page is what we would send to an overseas vendor before the first delivery.
Vendor B is fictional and its data is **synthetic**. The machine-readable version is [`contracts/vendor_b.json`](../contracts/vendor_b.json); every delivery is checked against it.

## Delivery

| Item | Agreement |
|---|---|
| Format | JSON Lines, UTF-8, one pitch per line |
| Schedule | One file per game day, by 01:00 Pacific Time the next day. After 05:00 we log it as late |
| Listing | `GET /vendor-b/deliveries?day=YYYY-MM-DD` returns delivery number, SHA-256 and row count |
| Re-delivery | Sending the same file again is safe. We compare SHA-256 and ignore duplicates |
| Corrections | Send the full day again. We re-check the last three days every morning and replace that day |

## Fields

| Field | Type | Unit / values | Required | Our column |
|---|---|---|---|---|
| `session` | string | one game | yes | `session` |
| `seq` | integer | 1, 2, 3 … within a session | yes | `seq` |
| `device` | string | device ID | yes | `device` |
| `home`, `away` | string | full team name | yes | matched to `game_pk` |
| `thrown_at` | string | ISO 8601, **UTC** | yes | `thrown_at`, and local `game_date` |
| `pitcher_id` | string | vendor's own ID, stable across games | yes | `vendor_player_id` |
| `pitcher_name` | string | | yes | used only for player matching |
| `pitcher_team` | string | full team name | yes | `team` |
| `throws` | string | `L`, `R` | yes | `throws` |
| `velocity_kmh` | number | **km/h**, 50–180 | yes | `release_speed` (mph) |
| `spin_rpm` | number | rpm, 0–4500 | no | `release_spin_rate` |
| `plate_x_cm`, `plate_z_cm` | number | **cm**, catcher's view | yes | `plate_x`, `plate_z` (ft) |
| `pitch_class` | string | Fastball, Sinker, Cutter, Slider, Curveball, Changeup, Splitter, Other | yes | `pitch_class` |

## What we do with bad data

| Problem | Our action |
|---|---|
| A row breaks a rule above | The row is quarantined with the reason. Other rows are loaded |
| More than half of the rows break a rule | The whole file is rejected |
| Median speed differs from the league feed by more than 5 mph | The day is put on hold. A range check cannot catch mph sent as km/h, because 95 is a valid km/h value |
| A player cannot be matched to exactly one person | The pitches are kept but not linked until a person confirms the match |
| Two games between the same teams on one day (doubleheader) | The file has no game number, so we cannot tell them apart. The day is put on hold instead of guessing |

## Questions we would ask before signing

1. Where along the ball's path is velocity measured? Release and plate speed differ by about 8%.
2. Are missed pitches reported, or silently absent from `seq`?
3. Are warm-up pitches included, and can they be flagged?
4. How often is each device calibrated, and can we get the calibration log?
5. Will `pitcher_id` stay the same if a name is corrected?
6. Can a game number be added for doubleheaders?
