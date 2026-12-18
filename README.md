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
* `pipeline/guide_deck.py` builds the user guide (`site/guide/market-lookup-guide.pptx`, linked on the home page)
  after each build, from the site's own sections, metrics, lenses and page text, so it always matches the site.
  To explain a new metric in plain English, add a line to `GUIDE` in that file; until then it is described from its label.
* `.github/workflows/refresh.yml` runs the pull every Monday, and whenever you press
  **Run workflow**, then publishes the site on GitHub Pages.
* `pipeline/sources.json` is the one list of sources: name, publisher, link, terms, whether it may be redistributed,
  how it is switched on, and the hosts it reads. Each build copies it to `site/data/sources.json` with that build's
  status for every source; the page footer and the CSV export's "Sources and terms" section read it. Add a source
  there when you add one to the pipeline (a test checks every entry is complete).

## When a source fails

* Every download retries with exponential backoff plus random jitter, honours a server's `Retry-After`, and counts
  rate limits per host. Saved files are re-checked with `If-None-Match` (ETag) and `If-Modified-Since`, so an
  unchanged file is not downloaded again, and are written in one step (never half-written).
* If a download fails and an older saved copy exists, the older copy is used. The BLS API answers are saved the same
  way, so a daily-limit refusal uses the last answer instead of dropping figures.
* If a source still produces nothing for a page, the figure from the last good build is kept for up to 45 days,
  marked "cached" with its date on the page, in the CSV and on the one-pager. A figure that is now suppressed, or a
  source that was switched off, is never carried.
* `site/data/build_health.json` lists, per source: status (ok, cached, rate_limited, partial, failed, off),
  latest data period (`as_of`) and when its file was fetched (`fetched_at`); plus BLS request counts, per-host
  retries and rate limits, every saved file's status and the QCEW consistency check.
* `pipeline/validate.py` checks the built data before it is published: every JSON file parses; meta.json,
  sources.json and build_health.json are complete; every figure has a value, period and source; page counts are not
  below a floor or 90% of the last good build; the US page exists; Hunt Valley, MD resolves to ZIP 21030; and no API
  key pattern appears. Any failure stops the workflow before the upload, so the previous site stays live.
* Tests (`tests/`, run by `.github/workflows/tests.yml` on every push, with no API calls): fallback and validation,
  QCEW suppression and same-county year-over-year maths, ZIP-to-county labelling and Hunt Valley, and a browser test
  that the page, CSV, one-pager and chart show the same numbers and status words for the same JSON.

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

Zillow Research, the Redfin Data Center and Apartment List publish free national files
(`pipeline/market_sources.py`). Zillow ("free for public use", attribution required) and Redfin (non-commercial use
with attribution; the site owner signed off on Dec 18, 2026 that this use fits) are on by default. Apartment List is on by
default too, by the owner's sign-off on the same date; its site terms allow personal, non-commercial use only and it
has no data licence, so written permission from Apartment List is still advisable. The repository variable
`COMPANY_SOURCES` controls them: empty or `on` = all three; `off` = none; `all`; or a list such
as `zillow,redfin`. Realtor.com figures come through FRED and are cited as Realtor.com, as FRED's terms ask.

GSA's lease inventory (federal government leases, with square footage and expiry dates) comes from
data.gov and is refreshed weekly. Each lease is placed in a county using its city name.


## Methods worth knowing

- **Hidden (suppressed) industry data.** BLS hides an industry where it would reveal one employer. An industry
  group's growth compares only cells disclosed in every compared year, on one definition and, for metros, one set of
  counties in every year. When less than 95% of the place's jobs can be compared that way, the page shows
  "Not reliable (suppressed data)" instead of a number. A group never falls back to a subset of its industries.
- **Population growth** from the Census yearly estimates and from the ACS survey (towns without estimates, ZIPs) are
  separate rows, never mixed in one row.
- **Scores and verdicts** (Demand, Supply, Pricing, Risk and the property-type verdict) average where each input falls
  among the same kind of place (percentile: 60+ favourable, 40-60 middle, under 40 unfavourable). Every input has the
  same weight. A missing input is left out, never counted as 0, and a score needs at least 2 inputs. An input with no
  percentile counts 67 if better than the US, 50 if in line, 33 if weaker. The page lists each score's parts ("How these
  scores were worked out"). Towns and ZIPs use their county's figure where they have none, labelled, and a ZIP's page
  says how it maps to its county. Verdict inputs show their "as of" period and source links; inputs three or more years
  apart get a vintage-gap warning. Rule-based, not a recommendation, and not an underwriting proxy (each property type
  says what it leaves out).
- **Peers**: the same kind of place within 2x the population and with a similar office-job share, from the same state
  first, then the same Census division, then the US; each pick lists its reason.
- **ZIP pages**: ACS 5-year and Zillow figures by ZIP (ZIPs with 1,000+ residents), opened next to the main county
  (largest share of 2020 Census residents, from Census tract populations and the 2020 ZCTA relationship files) and its
  metro. ZIP Business Patterns (establishments by industry, 5-year change) are by USPS ZIP code, which can differ
  slightly from the Census ZIP area.
- **Places that aren't Census towns** (e.g. Hunt Valley, MD) come from the USGS names file; a search for one points
  to the nearest ZIP and town by straight-line distance. A short curated list (`zips.CURATED`) covers common names
  whose nearest ZIP would be wrong, such as Hunt Valley, MD (ZIP 21030, Baltimore County).
- **Screener**: a minimum base per property type (office-using jobs for office), optional median household income
  band, and growth rates from small bases are pulled toward the list average in proportion to size before ranking.
  Each row notes its coverage (measures used, suppressed or cached inputs, a thin CMBS sample) and small markets.
- **QCEW roll-ups**: a metro's year-over-year change uses the metro's own BLS file only when its boundary matches today's
  in every year; otherwise the same set of today's counties in every year. A build-time guard skips any comparison
  whose county set differs between years and reports it in build_health.json.

## Known gaps

The site's "What this doesn't cover" panel lists the gaps, which come from the data itself:
* County Business Patterns and QCEW hide some industry figures, so some industry groups
  fall back to a narrower definition.
* The October 2025 BLS figures were never published because of the federal shutdown.
* Data that only paid providers have (asking office rents, vacancy and leasing comps from
  CoStar or CompStak) isn't included.
