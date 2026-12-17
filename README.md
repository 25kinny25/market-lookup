# Market lookup

Type any US metro, county, or town and get its market data, with sources, on one page:
population and migration, jobs, unemployment and wages by industry, incomes, housing and rents,
home prices, building permits, GDP and HUD fair market rents. It also includes market rents, home
values and sales activity from Zillow, Redfin and Apartment List, and the federal leases in GSA's inventory. Each figure links to the
government source it came from and shows the period it covers.

## How it works

* `pipeline/national.py` pulls every source in bulk for every metro, micro area and county in
  the US and writes one small JSON file per place into `site/data/`.
  `pipeline/market_pull.py` holds the metric definitions and maths. It is the same script
  that pulls a few markets into Excel on your own PC.
* `site/` is the website. It's plain HTML and JavaScript, with no server.
* `.github/workflows/refresh.yml` runs the pull every Monday, and whenever you press
  **Run workflow**, then publishes the site on GitHub Pages.

## One-time setup

1. **Settings → Secrets and variables → Actions → New repository secret.** Add each key you have:
   | Secret name | Where to get it |
   |---|---|
   | `BLS_API_KEY` | https://data.bls.gov/registrationEngine/ (required) |
   | `CENSUS_API_KEY` | https://api.census.gov/data/key_signup.html |
   | `FRED_API_KEY` | https://fredaccount.stlouisfed.org/apikeys |
   | `HUD_API_TOKEN` | https://www.huduser.gov/hudapi/public/register |
   | `BEA_API_KEY` | https://apps.bea.gov/API/signup/ |

   Secrets never appear in the code, the logs or the website.
2. **Settings → Pages → Source: GitHub Actions.** Free Pages hosting needs the repo to be public.
3. **Actions → Refresh data and publish site → Run workflow.**
   * To test it, first type a code such as `12580` (the Baltimore metro) in the box.
   * Then run it again with the box blank for the full national build. That run takes a few hours the first time. Later runs reuse cached downloads.

## Switching to a live server later (option B)

The website only talks to the data through `site/api.js`, using three calls: `meta()`,
`search(q)` and `location(id)`. To move to a live server:

1. Run a small server that answers `/meta`, `/search?q=` and `/location/{id}`. Have it return
   the same JSON as `national.py`'s `location_json()`, so the server can reuse that function.
2. In `site/config.js`, change `mode: "static"` to `mode: "live"` and set `base` to the server's URL.

You don't need to change anything else on the site.

## Company data and its terms

Zillow Research, the Redfin Data Center and Apartment List publish free national files, and the
pipeline reads them directly (`pipeline/market_sources.py`). Every figure is labelled with its
source. Redfin's download page says its data is for non-commercial use with attribution. Check
that this fits how you use the site. To leave all three out, set the repository variable or
environment variable `COMPANY_SOURCES=off`.

GSA's lease inventory (federal government leases, with square footage and expiry dates) comes from
data.gov and is refreshed weekly. Each lease is placed in a county using its city name.

## Known gaps

The site's "What this doesn't cover" panel lists the gaps, which come from the data itself:
* County Business Patterns and QCEW hide some industry figures, so some industry groups
  fall back to a narrower definition.
* The October 2025 BLS figures were never published because of the federal shutdown.
* Data that only paid providers have (asking office rents, vacancy and leasing comps from
  CoStar or CompStak) isn't included.
