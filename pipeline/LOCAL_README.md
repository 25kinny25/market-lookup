# Market screening data pull: setup and first run

Type in a list of US metros or counties. The script pulls about 20 demand and supply metrics for each one, plus the US as a benchmark, from free government data. Every number comes with its source, the period it covers and the exact request it came from.

## 1. Get the free API keys (about 10 minutes, once)

Each one is a short form. The key arrives by email, and for Census and BLS you have to click a link in that email before the key works.

| Key | Where | Needed? |
|---|---|---|
| BLS | https://data.bls.gov/registrationEngine/ | Yes. Without it BLS drops annual averages, so job growth comes out blank. |
| Census | https://api.census.gov/data/key_signup.html | Recommended. Works without one for a handful of locations. |
| FRED | https://fredaccount.stlouisfed.org/apikeys (make a free account, then "Request API Key") | Recommended. Adds house prices, listing prices and inventory, real GDP, housing cost level, and mortgage and Treasury rates. |
| HUD | https://www.huduser.gov/hudapi/public/register (register, confirm by email, log in, then "Create New Token") | Recommended. Adds Fair Market Rents. The token is long; paste the whole thing after `hud =`. |
| BEA | https://apps.bea.gov/API/signup/ | Optional. Adds per-capita personal income. |

## 2. Put the keys in a config file

1. In this folder, copy `config.example.ini` and rename the copy to `config.ini`.
2. Open `config.ini` in Notepad and paste each key after its `=`, for example `bls = 1234abcd...`.
3. Save it. Don't send `config.ini` to anyone or paste the keys into a chat. The script never prints them, and it swaps them for `YOUR_KEY` in every link it writes out.

## 3. Run it

1. Open **Anaconda Prompt** from the Start menu.
2. Go to this folder, for example:
   `cd %USERPROFILE%\Documents\market-screening`
3. Run it for the starter list in `locations.txt`:
   `python market_pull.py --file locations.txt`
   or type locations directly:
   `python market_pull.py "Raleigh, NC" "Baltimore County, MD"`

The first run takes a few minutes because it downloads reference files into `cache\`. Later runs are quicker.

### How to type a location

- Metro area: `City, ST`, using any principal city in the metro's name, e.g. `Towson, MD` or `Princeton, NJ`.
- County: `Name County, ST`, e.g. `Baltimore County, MD`. For independent cities, use `Baltimore city, MD`.
- By code: `cbsa:39580` or `county:24005`.

The script prints what each entry matched, e.g. `"Raleigh, NC" -> Raleigh-Cary, NC Metro Area`. Check that line. If something doesn't match, it lists the closest names.

## 4. What you get (in `output\`)

- `market_pull_<date>.xlsx`
  - **Scorecard**: metrics down the side, locations across, US last.
  - **Detail**: one row per number, with source, period, the request URL and when it was pulled.
  - **Versus US**: each metric minus the US value, so you can see at a glance where a market beats the country.
  - **Time series**: the yearly, quarterly or monthly history behind each trend (population, jobs, unemployment, house prices, listing prices, GDP), ready to chart.
  - **Checks**: automatic checks on every run. Two independent job counts (BLS CES and QCEW) and two population counts (ACS and Population Estimates) are compared; each value is tested against a normal range; missing metrics are listed; and any metric whose period differs from the US row is flagged. "Review" means worth a look, not necessarily wrong.
  - **Log**: anything that was missing or looked off.
- `market_pull_<date>.csv`: the same detail as a CSV.
- `markets.csv`, `employment.csv`, `sources.csv`: the files the online scorecard reads.

## What it covers

| Metric | Source | Level |
|---|---|---|
| Population, 5-year growth | Census Population Estimates | Metro, county |
| Net domestic and international migration per 1,000 | Census Population Estimates | Metro, county |
| Households, growth; median household income, real growth; share 65+; median age | Census ACS 1-year (5-year for small counties) | Metro, county |
| Bachelor's-degree share and its change; labor force participation; work-from-home share | Census ACS | Metro, county |
| Renter share, rental vacancy rate, median gross rent and real rent growth, rent as share of income, median home value | Census ACS | Metro, county |
| Jobs, 12-month growth, growth since 2019 | BLS CES (metro), BLS QCEW (county) | Metro, county |
| Job growth since 2019 for office-using, healthcare, retail, industrial and leisure/hospitality industries; office share; business establishments growth; average pay and real pay growth | BLS QCEW | Metro, county |
| Unemployment rate and 12-month change | BLS LAUS | Metro, county |
| Housing permits per 1,000 residents; permits per household added | Census Building Permits Survey | Metro, county |
| Per-capita personal income (optional) | BEA | Metro, county |
| House price growth, 1 year and per year over 5 | FHFA via FRED | Metro, county |
| Median listing price and 12-month change; active listings change | Realtor.com via FRED | Metro, county |
| Real GDP growth per year, 5 years | BEA via FRED | Metro, county |
| Housing cost level versus US (rent proxy) | BEA Regional Price Parities via FRED | Metro |
| HUD Fair Market Rent (1- and 2-bedroom), 1-year change, 5-year growth per year | HUD | Metro, county |
| 30-year mortgage rate and 10-year Treasury | Freddie Mac and Treasury via FRED | US |

## Trends it calculates

- **Growth per year (CAGR)** over 5 years for population, house prices and GDP, and since 2019 for jobs, so markets of different sizes compare fairly.
- **Momentum**: whether growth is speeding up or slowing down. Jobs compare the last 12 months with the 12 months before. Population compares the latest year with its 5-year average.
- **Versus US**: every metric's gap to the national figure.
- **History**: the full series behind each trend, on the Time series sheet.

HUD's USPS vacancy data isn't included: HUD only gives it to government agencies and nonprofits.

Industry job figures: BLS hides an industry's numbers where they would reveal a single large employer. The script uses the broadest industry definition that isn't hidden, uses the same year for every location and the US, and says in the Log and the period column which definition it used.

Not covered by free data: vacancy, rents, absorption, the commercial construction pipeline, cap rates and sales comps. Those come from CoStar or broker reports.

## If something goes wrong

Copy the whole Anaconda Prompt window, or the Log sheet, into the project thread. Leave your keys out. Most first-run problems are a key that hasn't been activated yet from its email, or a work network blocking a government site.
