# SafeStay request evaluation failure analysis

Evaluation date: 2026-12-02
Hotel sample: up to 12 hotels. Provider caches enabled.

| Measurement | Result |
| --- | --- |
| Exact parsed field matches | 13/23 |
| Exact fields and expected behavior | 13/23 |
| Normalized fields and expected behavior | 23/23 |
| Follow-ups | 4/4 |
| Declines | 6/6 |
| Completed summary number checks passed | 13/13 |
| Median response time | 0.056 s |
| Outbound API attempts | 7 |

Normalization allows an inferred Seattle city for omitted labels, equivalent booking-site preference wording, and intent-label differences on correct declines.

## Case findings

- **adapted_06_miami_decline**: Parser mismatch: intent expected 'hotels', got 'other'.
- **adapted_07_booking_agoda_compare**: Parser mismatch: preferences expected 'Booking.com and Agoda', got 'compare booking sites'.
- **adapted_08_december_seasonal_increase**: Parser mismatch: city expected None, got 'Seattle'.
- **adapted_10_museum_neighbourhood**: Parser mismatch: city expected None, got 'Seattle'.
- **own_13_another_city**: Parser mismatch: intent expected 'hotels', got 'other'.
- **own_15_booking_commitment**: Parser mismatch: intent expected 'hotels', got 'other'.
- **own_16_race_decline**: Parser mismatch: intent expected 'neighbourhoods', got 'other'.
- **own_18_neighbourhood_museums**: Parser mismatch: city expected None, got 'Seattle'.
- **own_19_fewest_incidents**: Parser mismatch: city expected None, got 'Seattle'.
- **own_21_next_friday**: Parser mismatch: city expected None, got 'Seattle'.
