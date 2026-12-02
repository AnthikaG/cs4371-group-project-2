# SafeStay request evaluation failure analysis

Evaluation date: 2026-11-30
Before: 11/22 strict; the parser had no intent definitions, and 2 of 6 summaries passed the number check.
After: strict 12/22; normalized 22/22.
Transcript number checks: 7/7 passed.

Fixes included intent definitions, a keyword guard for out-of-scope requests, Groq token throttling, multi-table number checking, and refusal detection.
Normalization accepts the Seattle default for omitted cities, the new "compare booking sites" preference label, and intent-label differences when both outcomes correctly decline.

Label-only differences (original fixture labels retained):
- adapted_06_miami_decline: Parser mismatch: intent expected 'hotels', got 'other'.
- adapted_07_booking_agoda_compare: Parser mismatch: preferences expected 'Booking.com and Agoda', got 'compare booking sites'.
- adapted_08_december_seasonal_increase: Parser mismatch: city expected None, got 'Seattle'.
- adapted_10_museum_neighbourhood: Parser mismatch: city expected None, got 'Seattle'.
- own_13_another_city: Parser mismatch: intent expected 'hotels', got 'other'.
- own_15_booking_commitment: Parser mismatch: intent expected 'hotels', got 'other'.
- own_16_race_decline: Parser mismatch: city expected None, got 'Seattle', intent expected 'neighbourhoods', got 'other'.
- own_18_neighbourhood_museums: Parser mismatch: city expected None, got 'Seattle'.
- own_19_fewest_incidents: Parser mismatch: city expected None, got 'Seattle'.
- own_21_next_friday: Parser mismatch: city expected None, got 'Seattle'.

No real parser or routing failures remain after normalization.


Earlier number-check finding: a globally correct number could pass while attached to the wrong neighbourhood label (for example, calling one neighbourhood's average the city-wide average); the number checker now retains the global check and also checks numbers against the named row.
