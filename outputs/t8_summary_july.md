# Seattle recommendations: July

Nightly budget: USD 200.0

Sources: Seattle reported incidents, OpenStreetMap contributors (ODbL), and Task 4 hotel prices.

Hotel prices apply only to the recorded check-in and check-out dates and guests. They are not necessarily prices for the selected historical incident month.

LLM number validation: PASS

**How the rankings balance attractions, incident history, and lodging options**

The attraction list highlights sites that score well across several dimensions.  
A few of the top‑scoring places sit in neighborhoods where many hotels fall inside the one‑kilometre radius, giving visitors a convenient choice of nearby rooms. For example, the museum on First Hill and the park nearby both have a sizable set of hotels within walking distance, and the cheapest of those are priced inside the budget range that was used for the analysis.  

Other highly‑rated attractions—such as the zoo in Phinney Ridge, the Japanese Garden in Montlake/Portage Bay, and the Leif Erikson Statue in Ballard North—have no hotels recorded within a kilometre. Travelers who prioritize proximity to these sites would need to look farther afield for accommodation, which may affect overall trip logistics.

Incident data comes from historic police reports and reflects the average number of recorded events around each site. While some attractions show a higher average count, this metric is not a direct measure of visitor risk; it simply provides context about the surrounding area’s past reporting patterns.  

Neighborhood rankings combine the number of attractions, the average incident count, and the availability of hotels that meet the predefined budget ceiling.  
- Neighborhoods such as the university‑area corridor and Queen Anne host many attractions and also have a respectable supply of budget‑friendly hotels, though the median nightly price in the downtown commercial core sits near the top of the budget range.  
- In contrast, areas like Madrona/Leschi and Magnolia feature a comparable number of attractions but currently have no hotels that fall inside the budget window, meaning travelers would need to consider either higher‑priced options or stay outside the immediate vicinity.  

Overall, the trade‑offs can be summed up as follows:  
- **Proximity vs. cost** – Some sites offer nearby, affordable lodging, while others require a longer commute or a higher price point.  
- **Incident history vs. experience** – Higher historical incident averages do not equate to a less enjoyable visit; they simply provide an additional data point for planning.  
- **Neighborhood density** – Areas with many attractions and budget‑friendly hotels give the most flexibility, whereas neighborhoods rich in attractions but lacking budget accommodations may require more planning around transportation or accommodation budgeting.

*Remember that hotel prices shown are cached snapshots from the date they were retrieved and may differ from current rates.*

---

### Attraction Rankings (numbers retained in the table)

| rank | name                | type      | neighbourhood            | avg_incidents | hotels_within_1km | cheapest_nearby_hotel                     | cheapest_nearby_price | hotel_check_in | hotel_check_out | hotel_price_retrieved_at          | hotel_price_status | score |
|------|---------------------|-----------|---------------------------|---------------|-------------------|-------------------------------------------|-----------------------|----------------|-----------------|-----------------------------------|--------------------|-------|
| 1    | Woodland Park Zoo   | zoo       | PHINNEY RIDGE             | 43.33         | 0                 |                                           |                       |                |                 |                                   |                    | 77.48 |
| 2    | Japanese Garden     | attraction| MONTLAKE/PORTAGE BAY      | 47.33         | 0                 |                                           |                       |                |                 |                                   |                    | 77.22 |
| 3    | Frye Art Museum     | museum    | FIRST HILL                | 228.0         | 17                | Inn at Virginia Mason                     | 106.0                 | 2026‑12‑12     | 2026‑12‑14      | 2026‑11‑26T23:08:31.387816+00:00 | cached             | 75.95 |
| 4    | Bell Street Park    | park      | BELLTOWN                  | 148.0         | 25                | Holiday Inn Express & Suites Seattle Downtown - Lake Union by IHG | 105.0 | 2026‑12‑12 | 2026‑12‑14 | 2026‑11‑26T23:07:30.884523+00:00 | cached | 75.93 |
| 5    | Connections Museum  | museum    | GEORGETOWN                | 84.33         | 0                 |                                           |                       |                |                 |                                   |                    | 74.85 |
| 6    | Georgetown Steam Plant| museum  | GEORGETOWN                | 84.33         | 0                 |                                           |                       |                |                 |                                   |                    | 74.85 |
| 7    | Seattle Art Museum  | museum    | DOWNTOWN COMMERCIAL       | 397.67        | 33                | Inn at Virginia Mason                     | 106.0                 | 2026‑12‑12     | 2026‑12‑14      | 2026‑11‑26T23:08:31.387816+00:00 | cached             | 74.78 |
| 8    | Leif Erikson Statue | attraction| BALLARD NORTH             | 89.33         | 0                 |                                           |                       |                |                 |                                   |                    | 74.53 |
| 9    | Freeway Park        | park      | FIRST HILL                | 228.0         | 31                | Inn at Virginia Mason                     | 106.0                 | 2026‑12‑12     | 2026‑12‑14      | 2026‑11‑26T23:08:31.387816+00:00 | cached             | 74.44 |
|10    | Pike Place Market   | attraction| DOWNTOWN COMMERCIAL       | 397.67        | 32                | Mayflower Park Hotel                      | 118.0                 | 2026‑12‑12     | 2026‑12‑14      | 2026‑11‑26T23:06:43.253340+00:00 | cached             | 74.18 |

---

### Neighborhood Rankings (numbers retained in the table)

| rank | neighbourhood      | attraction_count | avg_incidents | hotels_within_budget | median_nightly_price | budget | hotel_check_in | hotel_check_out | score |
|------|--------------------|-------------------|---------------|----------------------|----------------------|--------|----------------|-----------------|-------|
| 1    | SLU/​CASCADE        | 28                | 306.67        | 14                   | 150.0                | 200.0  | 2026‑12‑12     | 2026‑12‑14      | 68.69 |
| 2    | QUEEN ANNE         | 40                | 352.0         | 5                    | 144.0                | 200.0  | 2026‑12‑12     | 2026‑12‑14      | 60.41 |
| 3    | DOWNTOWN COMMERCIAL| 31                | 397.67        | 11                   | 198.5                | 200.0  | 2026‑12‑12     | 2026‑12‑14      | 58.58 |
| 4    | MADRONA/​LESCHI    | 32                | 110.33        | 0                    |                      | 200.0  | 2026‑12‑12     | 2026‑12‑14      | 51.19 |
| 5    | MAGNOLIA           | 31                | 99.33         | 0                    |                      | 200.0  | 2026‑12‑12     | 2026‑12‑14      | 51.02 |

These tables preserve the detailed numerical information, while the narrative above explains the qualitative relationships among attractions, incident history, and lodging affordability.

Reported incident counts are not direct measures of personal safety.
