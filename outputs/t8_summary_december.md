# Seattle recommendations: December

Nightly budget: USD 200.0

Sources: Seattle reported incidents, OpenStreetMap contributors (ODbL), and Task 4 hotel prices.

Hotel prices apply only to the recorded check-in and check-out dates and guests. They are not necessarily prices for the selected historical incident month.

LLM number validation: PASS

**How the rankings balance attractions, historic incident reports, and lodging affordability**

The highest‑scoring attractions showcase a mix of cultural, natural, and recreational experiences across the city.  
- The zoo in Phinney Ridge and the Japanese garden in Montlake/Portage Bay sit at the top of the list, offering distinctive outdoor experiences while having no hotels within a short walk. Visitors who prioritize proximity to lodging will need to travel a bit farther to stay in the city.  
- Museums such as the Frye Art Museum, the Seattle Art Museum, and the Connections Museum sit among the top‑ranked cultural sites. The Frye Art Museum benefits from a sizable cluster of nearby hotels, including an affordable option, whereas the Connections Museum has no hotels within a kilometre, which may require a longer commute from lodging.  
- Popular downtown attractions—including Pike Place Market, the Seattle Aquarium, and Freeway Park—combine high visitor interest with a dense supply of nearby hotels. Many of these hotels fall within a modest price range, though the historic incident levels reported for the downtown core are the highest among all neighbourhoods.  

The incident figures come from police reports and reflect historical reporting patterns; they do not directly quantify the risk a visitor might face at any given moment. Likewise, the hotel price information is drawn from a cached API snapshot and may differ from current market rates.

Neighbourhood‑level rankings illustrate similar trade‑offs.  
- The SLU / Cascade area offers a strong concentration of attractions and a good number of budget‑friendly hotels, but its historic incident level is relatively high.  
- Downtown Commercial also provides many attractions and several affordable lodging options, yet it shares the highest incident level of any neighbourhood.  
- Queen Anne presents the greatest count of attractions while still keeping many hotels within the budget, though its incident level is higher than in some outlying districts.  
- Madrona / Leschi and Magnolia have lower incident levels, but they lack budget‑friendly hotels within the defined price ceiling, meaning travelers would need to look at higher‑priced options or stay outside those neighbourhoods.

In short, the rankings highlight a spectrum: attractions with minimal nearby lodging often sit in quieter, lower‑incident areas, while the most vibrant, attraction‑dense districts provide abundant, affordable accommodation but also show higher historic incident counts. Travelers can use the tables below to see the exact numbers that underpin these observations and decide which balance of proximity, price, and historic incident context best fits their plans.

---

### Attraction Rankings (details)

| rank | name                | type      | neighbourhood            | avg_incidents | hotels within 1 km | cheapest nearby hotel                | cheapest nearby price | score |
|------|---------------------|-----------|--------------------------|---------------|-------------------|--------------------------------------|-----------------------|-------|
| 1    | Woodland Park Zoo   | zoo       | PHINNEY RIDGE            | 37.67         | 0                 | –                                    | –                     | 77.1  |
| 2    | Japanese Garden     | attraction| MONTLAKE/PORTAGE BAY     | 46.0          | 0                 | –                                    | –                     | 76.42 |
| 3    | Frye Art Museum     | museum    | FIRST HILL               | 184.33        | 17                | Inn at Virginia Mason                | 106.0                 | 75.45 |
| 4    | Bell Street Park    | park      | BELLTOWN                 | 127.67        | 25                | Holiday Inn Express & Suites … Lake Union | 105.0                 | 74.92 |
| 5    | Seattle Art Museum  | museum    | DOWNTOWN COMMERCIAL      | 310.0         | 33                | Inn at Virginia Mason                | 106.0                 | 74.91 |
| 6    | Pike Place Market   | attraction| DOWNTOWN COMMERCIAL      | 310.0         | 32                | Mayflower Park Hotel                 | 118.0                 | 74.31 |
| 7    | Freeway Park        | park      | FIRST HILL               | 184.33        | 31                | Inn at Virginia Mason                | 106.0                 | 73.94 |
| 8    | Seattle Aquarium    | aquarium  | DOWNTOWN COMMERCIAL      | 310.0         | 31                | Mayflower Park Hotel                 | 118.0                 | 73.7  |
| 9    | Plymouth Pillars Park| park     | FIRST HILL               | 184.33        | 30                | Inn at Virginia Mason                | 106.0                 | 73.33 |
|10    | Connections Museum  | museum    | GEORGETOWN               | 86.0          | 0                 | –                                    | –                     | 73.16 |

---

### Neighbourhood Rankings (details)

| rank | neighbourhood      | attraction_count | avg_incidents | hotels within budget | median nightly price | score |
|------|--------------------|-------------------|---------------|----------------------|----------------------|-------|
| 1    | SLU/CASCADE        | 28                | 264.67        | 14                   | 150.0                | 66.69 |
| 2    | DOWNTOWN COMMERCIAL| 31                | 310.0         | 11                   | 198.5                | 58.72 |
| 3    | QUEEN ANNE         | 40                | 352.0         | 5                    | 144.0                | 54.19 |
| 4    | MADRONA/LESCHI     | 32                | 84.33         | 0                    | –                    | 51.29 |
| 5    | MAGNOLIA           | 31                | 91.33         | 0                    | –                    | 49.85 |

*Sources: Seattle police incident reports, OpenStreetMap contributors, Task 4 hotel API results.*

Reported incident counts are not direct measures of personal safety.
