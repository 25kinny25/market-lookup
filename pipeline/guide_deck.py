"""
Builds the user guide deck (PowerPoint) for the market lookup site, from the site's own definitions.

Every build regenerates it, so it stays in step with the page:

* the sections, metrics, labels, units, sources, "better" directions and property-type lenses come from
  site/data/meta.json, which national.py writes at the end of each build;
* "How to use it", "What you'll see" and "How to read the numbers" are read from site/index.html;
* the key-number cards and the verdict rules are read from site/app.js;
* the worked example (Towson, Baltimore County, the Baltimore metro and the US) uses the built location files,
  when the build produced them.

What a metric means for commercial real estate is written below in GUIDE. A metric added later without an entry
still appears in the deck, described from its label, unit, source and direction, and the build log lists it so
a sentence can be added.

    python guide_deck.py                          after a build (reads site/data)
    python guide_deck.py --data some/folder       meta.json and loc/ from somewhere else
    python guide_deck.py --from-code              no build at hand: take sections, lenses and metrics from the code

Writes site/guide/market-lookup-guide.pptx. Needs python-pptx.
"""

import argparse
import datetime as dt
import html
import json
import math
import re
import sys
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt
from lxml import etree

HERE = Path(__file__).resolve().parent
SITE = HERE.parent / "site"
OUT = SITE / "guide" / "market-lookup-guide.pptx"
SITE_URL = "https://25kinny25.github.io/market-lookup/"
EXAMPLE = ["place-2478425", "county-24005", "cbsa-12580"]  # Towson, Baltimore County, Baltimore metro

# --------------------------------------------------------------------------- what each metric means

# metric -> (what it is, how to read it for commercial real estate). Keep each to a sentence or two.
GUIDE = {
    # people and households
    "pop_k": ("Residents, in thousands.", "Market size. Not ranked or colored: bigger isn't better or worse."),
    "pop_g1": ("Change in residents in the latest Census estimate year.", "Noisy year to year. Use it to spot a turn against the 5-year trend."),
    "pop_g5": ("Change in residents over five years (Census estimates).", "The core demand signal: more people means more households, shoppers, patients and workers."),
    "pop_g10": ("Change in residents over ten years.", "The long-run trend through a full cycle."),
    "net_mig_per1k": ("People moving in from elsewhere in the US minus people leaving, per 1,000 residents a year.", "Positive means the place is winning people from other places: the clearest sign of momentum."),
    "intl_mig_per1k": ("Immigrants minus emigrants, per 1,000 residents a year.", "Often holds up population in big metros even when people are leaving for other states."),
    "households_k": ("Households, in thousands (Census ACS).", "Households, not people, rent apartments, buy homes and shop."),
    "hh_g5": ("Household growth over about five years (ACS).", "Drives housing and retail demand. Compare it with permits to see if supply keeps up."),
    "median_age": ("Half of residents are older, half younger.", "Context only."),
    "age65_share": ("Share of residents aged 65 and over.", "More healthcare use per person, so a tailwind for medical office (that lens treats higher as better)."),
    "age65_g5": ("Growth in residents aged 65 and over, about five years.", "Fast growth means rising demand for doctors' visits and outpatient care."),
    "ba_share": ("Adults 25+ with at least a bachelor's degree.", "A proxy for an office-using, higher-earning workforce."),
    "ba_share_chg": ("Change in that share over about five years, in points.", "Rising means the place is attracting educated workers."),
    "irs_net_agi": ("Income of households moving in minus income of households moving out (IRS tax returns).", "Positive means migration is adding spending power."),
    "irs_in_agi": ("Average income per tax return of households moving in.", "Shows who is arriving: useful for retail and apartment positioning."),
    "irs_out_agi": ("Average income per tax return of households moving out.", "Compare with the income of those arriving."),
    # jobs
    "jobs_k": ("Payroll jobs, in thousands.", "Size of the job base. Not ranked."),
    "job_g1": ("Job change over the last 12 months, same month a year apart (BLS monthly survey).", "The most current read on the local economy. Published for metros and some large counties."),
    "job_g1_annual": ("Job change in the latest full year, from QCEW (a near-complete count from unemployment-insurance records).", "Used where the monthly survey isn't published, which covers most counties. Older but more complete."),
    "job_g5": ("Job growth since 2019.", "How far the place has come past its pre-COVID level."),
    "job_g10": ("Job growth over ten years.", "Long-run economic strength."),
    "job_cagr": ("Job growth per year since 2019.", "The 'since 2019' figure as an annual pace."),
    "office_jobs_share": ("Share of private jobs in finance, information, and professional and business services.", "Depth of the office tenant base. Not colored. Shown as 'Not reliable' where BLS hides part of the group."),
    "office_jobs_g1": ("Office-using job growth over one year.", "Recent direction of office demand."),
    "office_jobs_g5": ("Office-using job growth since 2019 (finance, information, professional services).", "The best free proxy for office demand; 'since 2019' captures the post-pandemic reset."),
    "office_jobs_g10": ("Office-using job growth over ten years.", "Long-run office demand."),
    "health_jobs_g1": ("Private healthcare job growth over one year (NAICS 62).", "Recent direction of medical demand."),
    "health_jobs_g5": ("Private healthcare job growth since 2019 (NAICS 62).", "Main medical office demand driver, and steady through recessions."),
    "health_jobs_g10": ("Private healthcare job growth over ten years.", "Long-run medical demand."),
    "retail_jobs_g5": ("Retail trade job growth since 2019.", "Tracks store openings and consumer spending."),
    "industrial_jobs_g5": ("Manufacturing, wholesale, transportation and warehousing job growth since 2019.", "Industrial and logistics demand."),
    "leisure_jobs_g5": ("Restaurant, hotel and entertainment job growth since 2019.", "Consumer spending and visitors."),
    "estabs_g5": ("Growth in private business locations since 2019 (QCEW).", "More firms means more tenants of every size."),
    "lfpr": ("Share of people 16+ working or looking for work.", "Higher means more available labor: matters for industrial users and for growth."),
    "wfh_share": ("Share of workers who mostly work from home.", "Higher means less office space per worker: a structural headwind for office. Not colored."),
    "gdp_cagr5": ("Real GDP growth per year over five years (BEA).", "Growth of the local economy's output after inflation."),
    "qwi_hire_rate": ("Private hires over the last four quarters as a share of jobs (Census QWI).", "Churn, not growth: high hiring can just mean high turnover. Not colored or scored."),
    "qwi_office_hire_rate": ("The same hiring rate, office-using industries only.", "Churn, not growth. Not colored or scored."),
    "qwi_net_rate": ("Jobs added minus jobs cut at private employers over the last four quarters, as a share of jobs (Census QWI).", "Net job growth at existing and new employers: positive means more workers needing space."),
    "qwi_office_net_rate": ("The same net job change, office-using industries only.", "Net growth of office-using employers."),
    "office_jobs_k": ("Office-using jobs (information, finance and professional services), annual average (QCEW).", "The size of the office tenant base: growth from a small base moves a lot on a few hires."),
    "pop_g5_acs": ("Population change between two Census surveys (ACS) about five years apart.", "Used where yearly estimates don't exist (unincorporated towns, ZIPs). Kept in its own row, never mixed with the estimates row."),
    "college_share": ("College and graduate students as a share of residents (ACS).", "Over 10% flags a college town: students lower measured income and raise renter share."),
    "qwi_turnover": ("Share of private jobs that turn over each quarter.", "Context: high churn can mean growth or instability."),
    "bds_entry_rate": ("New establishments as a share of all (Census BDS).", "Business dynamism: new, often small, tenants."),
    "bds_exit_rate": ("Establishments closed as a share of all.", "Lower is better."),
    "bds_net_rate": ("Openings minus closings, in points.", "Positive means net new businesses that need space."),
    "cbp_office_estabs_g5": ("Five-year change in office-using business locations (County Business Patterns).", "A count of potential office tenants, not of jobs."),
    "cbp_med_estabs": ("Doctors', dentists' and other health practitioners' offices.", "Size of the medical office tenant base."),
    "cbp_med_per10k": ("Practitioners' offices per 10,000 residents.", "High: an established medical hub (or a crowded one). Low: possibly under-served."),
    "cbp_med_estabs_g5": ("Five-year change in practitioners' offices.", "Growth means an expanding medical tenant base."),
    # income
    "med_hhi": ("Median household income (ACS).", "Spending power: supports rents and retail sales."),
    "inc_g5_real": ("Change in median household income after inflation, about five years.", "Rising real income means more room to pay rent and to spend."),
    "pcpi": ("Personal income per resident (BEA), including investment income and benefits.", "A broader income measure than household income."),
    "pcpi_g5": ("Per-capita income growth over five years, before inflation.", "Compare with the after-inflation version."),
    "pcpi_g5_real": ("Per-capita income growth over five years, after inflation.", "Real gains in spending power."),
    "pcpi_g10": ("Per-capita income growth over ten years, before inflation.", "Long-run income trend."),
    "avg_pay": ("Average annual pay per job (QCEW).", "Higher-value jobs; for industrial users it is also labor cost."),
    "avg_pay_g5_real": ("Average pay growth since 2019, after inflation.", "Whether local wages beat inflation."),
    # supply
    "permits_units": ("Housing units authorized by building permits in the latest full year.", "The housing pipeline. Not colored: more supply is neither simply good nor bad."),
    "permits_g1": ("Change in permitted units vs the year before.", "Direction of new housing supply."),
    "permits_g5": ("Change in permitted units vs five years earlier.", "For retail, a rising count means rooftops on the way."),
    "permits_per1k": ("Units permitted per 1,000 residents a year.", "Building intensity, comparable across big and small places."),
    "permits_per_new_hh": ("Units permitted per household added.", "Near 1: supply keeps pace. Well above 1: building ahead of demand (oversupply risk). Below 1: demand outrunning supply."),
    "permits_mf_share": ("Share of permitted units in buildings of 5+ units.", "High means an apartment pipeline: new competition for existing multifamily."),
    # rents
    "zori": ("Zillow's typical asking rent, all rental types.", "Market rent level for new leases."),
    "zori_g1": ("Change in Zillow asking rent over 12 months.", "Rent growth is an owner's revenue growth."),
    "zori_cagr5": ("Zillow asking rent growth per year over five years.", "Trend rent growth."),
    "al_rent": ("Apartment List's rent estimate, all unit sizes.", "A second opinion on apartment rents."),
    "al_rent_g1": ("Change in Apartment List rent over 12 months.", "A second opinion on rent growth."),
    "al_vacancy": ("Apartment List's apartment vacancy index.", "Monthly and current. Lower means a tighter market."),
    "al_vacancy_chg": ("Change in that vacancy index over 12 months, in points.", "Rising means the market is softening."),
    "fmr_1br": ("HUD Fair Market Rent for a 1-bedroom: about the 40th percentile gross rent, set yearly.", "Available almost everywhere; a floor reference and the voucher rent."),
    "fmr_2br": ("HUD Fair Market Rent for a 2-bedroom.", "Fills in where Zillow doesn't cover a place."),
    "fmr_g1": ("Change in the 2-bedroom Fair Market Rent this year.", "Rent growth where Zillow is missing."),
    "fmr_cagr5": ("2-bedroom Fair Market Rent growth per year over five years.", "Trend rent growth where Zillow is missing."),
    "median_rent": ("Median gross rent (rent plus utilities) paid by all renters (ACS).", "Includes long-time tenants, so it lags market asking rents."),
    "rent_g5_real": ("Change in median gross rent after inflation, about five years.", "Real rent growth across all renters."),
    "rent_to_income": ("Median rent as a share of median household income.", "Higher means less affordable and less room to push rents. Lower is better."),
    "renter_share": ("Share of households that rent.", "Depth of the renter pool."),
    "rental_vacancy": ("Census rental vacancy rate (ACS).", "Lower means a tighter rental market."),
    # home values and sales
    "zhvi": ("Zillow's typical home value.", "Wealth and the cost of owning vs renting."),
    "zhvi_g1": ("Change in Zillow home value over 12 months.", "Housing market direction."),
    "zhvi_cagr5": ("Zillow home value growth per year over five years.", "Trend home price growth."),
    "zhvi_g10": ("Change in Zillow home value over ten years.", "Long-run appreciation."),
    "hpi_g1": ("FHFA house price index change over one year (repeat sales of the same homes).", "The most reliable price trend, as it compares like with like."),
    "hpi_cagr5": ("FHFA house price growth per year over five years.", "Trend appreciation."),
    "hpi_g10": ("FHFA house price growth over ten years.", "Long-run appreciation."),
    "rf_price": ("Median home sale price (Redfin).", "What homes actually sold for."),
    "rf_price_g1": ("Change in Redfin median sale price over 12 months.", "Direction of sale prices."),
    "rf_sold_g1": ("Change in homes sold over 12 months (Redfin).", "Sales activity: liquidity of the market."),
    "rf_dom": ("Median days on market (Redfin).", "Fewer days means a faster, tighter market."),
    "rf_supply": ("Months of supply: listings divided by monthly sales (Redfin).", "Lower means a seller's market."),
    "rf_sale_to_list": ("Average sale price as a share of list price (Redfin).", "Above 100% means homes sell over asking."),
    "rf_inventory_g1": ("Change in homes for sale over 12 months (Redfin).", "Rising inventory means a cooling market."),
    "list_price": ("Median listing price (Realtor.com via FRED).", "Asking prices."),
    "list_price_g1": ("Change in median listing price over 12 months.", "Direction of asking prices."),
    "inventory_g1": ("Change in active listings over 12 months (Realtor.com).", "Rising means more choice for buyers."),
    "home_value": ("Median owner-reported home value (ACS).", "Fills in where Zillow doesn't cover a place."),
    # cost of living
    "rpp_all": ("Overall price level vs the US (BEA Regional Price Parity, US = 100).", "110 means prices about 10% above average: read incomes against it."),
    "rpp_housing": ("Housing cost level vs the US (US = 100).", "How expensive housing is relative to the nation."),
    # risk
    "unemp": ("Unemployment rate, latest month (not seasonally adjusted, so compare with the US for the same month).", "Lower is better: a tight labor market supports spending and expansion."),
    "unemp_chg": ("Change in the unemployment rate vs a year earlier, in points.", "Rising means the labor market is weakening."),
    "top_lq": ("The most concentrated industry's share of local jobs divided by its US share (location quotient). The 'As of' text names the industry.", "1.0 is the US mix. 1.5 or more means heavy reliance on one industry: concentration risk."),
    "fed_jobs_share": ("Federal government share of all jobs.", "Exposure to federal budget and workforce cuts: important around Washington and Baltimore."),
    "fed_lq": ("Federal job concentration vs the US (location quotient).", "Above 1 means more federal-dependent than the US."),
    "job_g1_prior": ("Job growth in the 12 months before the latest 12.", "Compare with the latest year to see momentum."),
    "job_accel": ("Latest 12-month job growth minus the 12 months before, in points.", "Positive means job growth is speeding up."),
    "pop_accel": ("Latest year's population growth minus the 5-year annual pace, in points.", "Positive means population growth is speeding up."),
    "pop_cagr5": ("Population growth per year over five years.", "The 5-year growth as an annual pace."),
    "nri_score": ("FEMA National Risk Index score, 0 to 100.", "Higher means more natural-hazard risk than more US counties: insurance cost and resilience."),
    "nri_eal_rate": ("Expected yearly natural-hazard loss per $1M of building value (FEMA).", "An insurance and capital-cost read."),
    "fed_contracts": ("Federal contract dollars performed here last fiscal year (USAspending).", "Size of the contractor economy, a source of office tenants."),
    "fed_contracts_pc": ("Federal contract dollars per resident.", "Dependence on federal spending, comparable across sizes."),
    "fed_contracts_g5": ("Change in federal contract dollars vs five years earlier.", "Whether that contractor base is growing."),
    # CMBS
    "cmbs_n": ("Properties backing securitized (CMBS) loans here.", "How much of the local stock is visible through public loan filings."),
    "cmbs_bal": ("Total CMBS loan balance on those properties.", "Size of the visible loan pool."),
    "cmbs_office_bal": ("Office share of that loan balance.", "How office-heavy the local CMBS exposure is."),
    "cmbs_dlq": ("Share of CMBS balance 30+ days late or past maturity.", "Distress in the existing stock. Lower is better; high can also mean buying opportunities."),
    "cmbs_low_dscr": ("Share of CMBS balance whose property income doesn't cover the loan payment (DSCR under 1.0x).", "Loans likely to need a fix soon. Lower is better."),
    "cmbs_office_occ": ("Average occupancy of CMBS-financed office buildings, weighted by loan balance.", "The closest free read on office occupancy. Higher is better."),
    "cmbs_retail_occ": ("Average occupancy of CMBS-financed retail properties.", "A read on retail occupancy. Higher is better."),
    # GSA
    "fed_leases": ("Federal government leases in GSA's inventory.", "Count of federal tenants."),
    "fed_lease_ksf": ("Space leased by the federal government (GSA).", "Size of federal tenant demand."),
    "fed_lease_exp24_ksf": ("Federally leased space expiring within 24 months.", "Space that may move, shrink or renew."),
    "fed_lease_exp24_share": ("Share of federally leased space expiring within 24 months.", "Rollover risk for landlords, or a chance to compete for relocations. Lower is better."),
    # rates
    "mortgage30": ("30-year fixed mortgage rate, US (Freddie Mac).", "Cost of owning; also sets the rent-vs-buy trade-off."),
    "mortgage30_chg": ("Change in the 30-year mortgage rate over 12 months, in points.", "Direction of financing costs."),
    "treasury10": ("10-year Treasury yield, US.", "The benchmark for commercial mortgage rates and cap rates."),
    "cpi_g1": ("US consumer price inflation over 12 months.", "Used to put growth figures in real terms."),
    # property records
    "prop_n": ("Commercial, industrial, apartment and hotel properties on the state tax roll.", "Size of the commercial stock."),
    "prop_value": ("Assessed value of those properties (MD and DC).", "Rough scale of the commercial tax base."),
    "prop_office_n": ("Office properties on the tax roll (MD and DC).", "Count of office buildings."),
    "prop_medical_n": ("Medical office properties on the tax roll (MD and DC).", "Count of medical office buildings."),
    "prop_office_sf": ("Office building space on the tax roll (MD).", "Size of the office inventory."),
    "prop_retail_sf": ("Retail building space on the tax roll (MD).", "Size of the retail inventory."),
    "prop_ind_sf": ("Industrial and warehouse space on the tax roll (MD).", "Size of the industrial inventory."),
    "prop_yr_med": ("Median year built, commercial and industrial buildings.", "Age of the stock."),
    "prop_sales_n": ("Commercial property sales in the latest 12 months ($250k+ market sales).", "How liquid the market is."),
    "prop_sales_vol": ("Commercial property sales volume in the latest 12 months.", "Dollar liquidity."),
    "prop_sales_g": ("Change in sales volume vs the 12 months before.", "Whether investment activity is picking up."),
    "prop_office_psf": ("Median office sale price per square foot, latest 24 months (MD).", "A pricing reference for office deals."),
    "prop_retail_psf": ("Median retail sale price per square foot, latest 24 months (MD).", "A pricing reference for retail deals."),
    "prop_ind_psf": ("Median industrial sale price per square foot, latest 24 months (MD).", "A pricing reference for industrial deals."),
    "prop_built_pre1980": ("Share of commercial and industrial buildings built before 1980.", "Older stock: obsolescence, or repositioning opportunities."),
    "prop_built_2000": ("Share built in 2000 or later.", "Newer stock that competes on quality."),
    # HUD-USPS
    "bus_vac_rate": ("Share of business addresses where no mail has been collected for 90+ days (HUD-USPS).", "The closest free, nationwide proxy for commercial vacancy. Lower is better."),
    "bus_vac_chg": ("Change in that vacant share vs a year earlier, in points.", "Rising means more empty business space."),
    "bus_addr": ("Business addresses the Postal Service delivers to.", "Size of the business address base behind the vacancy share."),
}

# the figures to learn first, in order; any missing from this build are skipped
KEY_METRICS = [
    ("pop_g5", "Is the place growing?"),
    ("net_mig_per1k", "Are people choosing to move here?"),
    ("job_g1", "Is the economy adding jobs right now?"),
    ("office_jobs_g5", "Is office demand growing?"),
    ("unemp", "How tight is the labor market?"),
    ("inc_g5_real", "Is spending power rising?"),
    ("zori_g1", "Are rents rising?"),
    ("permits_per_new_hh", "Is supply keeping up, or running ahead?"),
    ("top_lq", "Does it lean on one industry?"),
    ("fed_jobs_share", "How exposed is it to federal cuts?"),
    ("cmbs_dlq", "Is the existing stock in distress?"),
    ("bus_vac_rate", "How much business space is empty?"),
]

# what each property-type lens is for, and what to look for (an unknown lens gets a generic line)
LENS_NOTES = {
    "Office": ("Office demand comes from office-using jobs: finance, information and professional services.",
               ["Office job growth since 2019 above the US, and still positive over the last year",
                "Office hiring rate and new office businesses: tenants that are growing",
                "Work-from-home share: higher means less space per worker",
                "Federal jobs, contracts and GSA leases: exposure to federal cuts, and leases that may move",
                "CMBS office occupancy and delinquency: how the existing buildings are doing"]),
    "Medical office": ("Medical office demand follows an aging population, healthcare employment and income.",
                       ["Growth in residents 65+ and their share of the population",
                        "Healthcare job growth since 2019 (steady through recessions)",
                        "Practitioners' offices per 10,000 residents: hub or under-served",
                        "Population growth and migration: new patients",
                        "Income: payer mix and ability to pay"]),
    "Retail": ("Retail demand is rooftops times spending power.",
               ["Median household income and its growth after inflation",
                "Population and household growth, plus permits: rooftops on the way",
                "Income of households moving in (IRS): who is arriving",
                "Retail job growth and net business formation",
                "Price level (RPP): read incomes against local costs"]),
    "Industrial": ("Industrial demand follows goods-producing and logistics jobs, labor and access to people.",
                   ["Manufacturing, wholesale and warehousing job growth since 2019",
                    "Labor force participation and average pay: labor supply and cost",
                    "Real GDP growth and new business locations",
                    "Most concentrated industry: reliance on one sector",
                    "FEMA hazard loss rate: insurance and resilience"]),
    "Multifamily": ("Apartment returns come from rent growth and occupancy, set against new supply.",
                    ["Asking rent level and 12-month change (Zillow, Apartment List)",
                     "Vacancy (Apartment List monthly, Census annual)",
                     "Renter share and rent-to-income: depth of the pool and room to push rents",
                     "Permits per household added and apartment share of permits: the supply wave",
                     "Job and household growth: where new renters come from"]),
}

# how often each build step's source publishes, and its usual lag (typical, for reading 'As of')
CADENCE = {
    "population": ("Census population estimates", "Yearly, as of July 1", "Released about 6 to 9 months later"),
    "ACS": ("Census American Community Survey", "Yearly; 1-year for places of 65,000+, 5-year average for smaller", "About 9 to 12 months after the year ends"),
    "BLS": ("BLS monthly jobs (CES) and unemployment (LAUS)", "Monthly", "About 1 to 2 months"),
    "QCEW": ("BLS QCEW, the full count of jobs and pay", "Quarterly and yearly", "About 6 months for a quarter, 9 or more for a full year"),
    "permits": ("Census building permits", "Yearly totals", "A few months after the year ends"),
    "FRED": ("FRED: FHFA prices, Realtor.com, rates, price parities", "Monthly to yearly, by series", "Days (rates) to a year or more (price parities)"),
    "HUD": ("HUD Fair Market Rents", "Yearly, for the federal fiscal year", "Set ahead of the year"),
    "BEA": ("BEA income and GDP", "Yearly", "About 12 to 15 months"),
    "Zillow": ("Zillow rents and home values", "Monthly", "About 1 month"),
    "Redfin": ("Redfin sales", "Monthly", "About 1 month"),
    "Apartment List": ("Apartment List rents and vacancy", "Monthly", "About 1 month"),
    "GSA": ("GSA federal lease inventory", "Weekly", "Days"),
    "BDS": ("Census Business Dynamics Statistics", "Yearly", "About 2 years"),
    "CBP": ("Census County Business Patterns", "Yearly", "About 1.5 to 2 years"),
    "QWI": ("Census Quarterly Workforce Indicators", "Quarterly", "About 9 to 12 months"),
    "IRS": ("IRS migration data", "Yearly", "About 2 years"),
    "USAspending": ("USAspending federal contracts", "Federal fiscal year", "Under a year"),
    "FEMA": ("FEMA National Risk Index", "Updated every year or two", "Slow-moving"),
    "CMBS": ("SEC EDGAR CMBS loan filings", "Monthly, per loan", "About 1 month"),
    "property records": ("MD, NJ and DC tax rolls", "Updated by each state", "Weeks to months"),
    "HUD-USPS": ("HUD-USPS vacant addresses", "Quarterly", "One quarter, once the files are added"),
}

# --------------------------------------------------------------------------- reading the site's own files


def read_page_text(index_html):
    """'What you'll see', 'How to use it' and 'How to read the numbers', from the home page."""
    src = index_html.read_text(encoding="utf-8") if index_html.exists() else ""
    clean = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s)).strip()  # noqa: E731
    what = [(clean(h), clean(p)) for h, p in re.findall(r'<div class="what"><h3>(.*?)</h3><p>(.*?)</p></div>', src, re.S)]
    steps = []
    m = re.search(r'<ol class="steps">(.*?)</ol>', src, re.S)
    for li in re.findall(r"<li>(.*?)</li>", m.group(1) if m else "", re.S):
        b = re.match(r"\s*<strong>(.*?)</strong>(.*)", li, re.S)
        steps.append((clean(b.group(1)), clean(b.group(2)).lstrip(": ")) if b else ("", clean(li)))
    about = []
    m = re.search(r'<details class="panel" id="about">(.*?)</details>', src, re.S)
    for li in re.findall(r"<li>(.*?)</li>", m.group(1) if m else "", re.S):
        b = re.match(r"\s*<strong>(.*?)</strong>\s*:?(.*)", li, re.S)
        if b:
            rest = clean(b.group(2)).lstrip(": ")
            # several <strong> parts in one item ("—" ... "Source failed"): keep the whole sentence
            about.append((clean(b.group(1)), rest))
        else:
            about.append(("", clean(li)))
    tools = re.findall(r'<button id="(\w+)" type="button"[^>]*>(.*?)</button>', src)
    return {"what": what, "steps": steps, "about": about, "tools": [clean(t) for _, t in tools]}


def read_app_rules(app_js):
    """The verdict inputs per property type, and the key-number cards, from app.js."""
    src = app_js.read_text(encoding="utf-8") if app_js.exists() else ""
    verdict = {}
    m = re.search(r"const VERDICT = \{(.*?)\};", src, re.S)
    for name, keys in re.findall(r'^\s*"?([A-Za-z ]+?)"?:\s*\[(.*?)\]', m.group(1) if m else "", re.M):
        verdict[name.strip()] = [k.split("|") for k in re.findall(r'"([^"]+)"', keys)]
    cards = []
    m = re.search(r"const KEY = \[(.*?)\n  \];", src, re.S)
    for line in (m.group(1) if m else "").splitlines():
        k = re.search(r'\{ k: "(\w+)"', line)
        lab = re.search(r'label: "([^"]+)"', line)
        if k and lab:
            cards.append((k.group(1), lab.group(1)))
    return {"verdict": verdict, "cards": cards}


def meta_from_code():
    """When no build is at hand: the same sections, lenses and metrics national.py would write."""
    import national as N  # noqa: E402
    M, X, C, HU, PR = N.M, N.X, N.C, N.HU, N.PR
    sections = [(n, list(k)) for n, k in N.SECTIONS]
    N.S.register()  # Zillow, Redfin, Apartment List (their metrics sit in the sections above)
    X.register()
    for sec, keys in sections:
        keys.extend(k for k in X.SECTION_ADDS.get(sec, []) if k not in keys)
    better = dict(N.BETTER)
    better.update(X.BETTER)
    for mod in (C, HU, PR):
        mod.register()
        at = next(i for i, (n, _) in enumerate(sections) if n.startswith("Federal"))
        sections.insert(at, (mod.SECTION[0], list(mod.SECTION[1])))
        better.update(mod.BETTER)
    return {"built": "", "from_code": True,
            "metrics": {k: {"label": v[0], "unit": v[1], "source": v[2], "page": v[3], "step": N.step_of(v[2]),
                            "better": better.get(k, 0)} for k, v in M.METRICS.items()},
            "sections": sections, "lenses": N.LENSES, "blind_spots": N.BLIND_SPOTS, "down": []}


# --------------------------------------------------------------------------- number formats (as on the page)

RATE_UNITS = {"%", "%/yr", "pts"}


def fmt(meta, k, v):
    if v is None:
        return "—"
    m = meta["metrics"].get(k, {})
    unit = m.get("unit", "")
    signed = bool(re.search(r"growth|change|momentum|minus", m.get("label", ""), re.I))
    if abs(v) < 0.05 and unit in RATE_UNITS:
        v = 0.0
    sg = lambda x, s: ("+" if signed and x > 0 else "") + s  # noqa: E731
    if unit == "%":
        return sg(v, f"{v:,.1f}%")
    if unit == "%/yr":
        return sg(v, f"{v:,.1f}%/yr")
    if unit == "pts":
        return sg(v, f"{v:,.1f} pts")
    if unit == "$":
        a = abs(v)
        s = f"${a / 1e9:.2f}B" if a >= 1e9 else f"${a / 1e6:.2f}M" if a >= 1e6 else f"${round(a):,}"
        return ("−" if v < 0 else "") + s
    if unit == "$/month":
        return f"${round(v):,}/mo"
    if unit == "thousands":
        return f"{v / 1000:.2f}M" if v >= 1000 else f"{v:,.1f}K"
    if unit == "ratio":
        return f"{v:.2f}"
    if unit == "count":
        return f"{round(v):,}"
    if unit == "$/sf":
        return f"${round(v):,}/sf"
    if unit == "thousand sq ft":
        return f"{v / 1000:.2f}M sf" if v >= 1000 else f"{round(v):,}K sf"
    return sg(v, f"{v:,.1f}")


def judge(meta, k, v, u):
    """'good' / 'bad' / '' exactly as the page colors a cell (blue / orange / none)."""
    if v is None:
        return ""
    if u is None and k == "net_mig_per1k":
        u = 0
    if u is None:
        return ""
    m = meta["metrics"].get(k, {})
    b, unit = m.get("better", 0), m.get("unit", "")
    if not b:
        return ""
    if unit in RATE_UNITS or unit in ("per 1,000", "years"):
        d = v - u
        d = 0 if abs(d) < 0.05 else d
    elif unit in ("count", "thousand sq ft", "thousands") or not u:
        return ""
    else:
        d = (v / u - 1) * 100
        d = 0 if abs(d) < 0.5 else d
    if not d:
        return ""
    return "good" if d * b > 0 else "bad"


def describe(meta, k):
    """(what it is, how to read it) for a metric; built from its definition when GUIDE has no entry."""
    if k in GUIDE:
        return GUIDE[k]
    m = meta["metrics"].get(k, {})
    b = m.get("better", 0)
    read = {1: "Higher is better for the demand case.", -1: "Lower is better for the demand case."}.get(
        b, "Context: not colored or ranked.")
    return (m.get("label", k) + ".", read)


def short_label(lab, n=58):
    lab = re.sub(r" \(.*?\)", "", lab).split(":")[0]
    return lab if len(lab) <= n else lab[:n - 1].rsplit(" ", 1)[0] + "…"


def better_word(b):
    return {1: "Higher", -1: "Lower"}.get(b, "Depends")


# --------------------------------------------------------------------------- deck styling

NAVY = RGBColor(0x15, 0x2C, 0x44)
BLUE = RGBColor(0x1F, 0x6F, 0xC7)       # the page's "better than the US"
ORANGE = RGBColor(0xB8, 0x54, 0x1C)     # the page's "weaker than the US"
INK = RGBColor(0x1B, 0x1B, 0x19)
MUTED = RGBColor(0x5E, 0x5E, 0x58)
LINE = RGBColor(0xDD, 0xDB, 0xD4)
TINT = RGBColor(0xEE, 0xF4, 0xFB)       # card fill
TINT_O = RGBColor(0xFB, 0xEF, 0xE7)
GREY = RGBColor(0xF3, 0xF3, 0xF1)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
ICE = RGBColor(0xB9, 0xCF, 0xE6)
FONT = "Calibri"
W, H = 13.333, 7.5
LM = 0.6                                 # left/right margin


class Deck:
    def __init__(self, meta, built_txt):
        self.p = Presentation()
        self.p.slide_width, self.p.slide_height = Inches(W), Inches(H)
        self.blank = self.p.slide_layouts[6]
        self.meta = meta
        self.built_txt = built_txt
        self.n = 0
        self.section = ""

    # ---- primitives
    def text(self, s, x, y, w, h, txt, size=16, bold=False, color=INK, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
             italic=False, name=None):
        tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        if name:
            tb.name = name
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = anchor
        runs = txt if isinstance(txt, list) else [txt]
        first = True
        for para in runs:
            p = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            p.alignment = align
            parts = para if isinstance(para, list) else [(para, {})] if isinstance(para, str) else [para]
            for part in parts:
                t, o = (part, {}) if isinstance(part, str) else part
                r = p.add_run()
                r.text = t
                f = r.font
                f.name = FONT
                f.size = Pt(o.get("size", size))
                f.bold = o.get("bold", bold)
                f.italic = o.get("italic", italic)
                f.color.rgb = o.get("color", color)
        return tb

    def bullets(self, s, x, y, w, h, items, size=16, color=INK, gap=6, bullet_color=BLUE):
        tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        for i, it in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            pPr = p._p.get_or_add_pPr()
            pPr.set("marL", str(int(Inches(0.28))))
            pPr.set("indent", str(int(-Inches(0.28))))
            bc = etree.SubElement(pPr, qn("a:buClr"))
            etree.SubElement(bc, qn("a:srgbClr")).set("val", str(bullet_color))
            etree.SubElement(pPr, qn("a:buFont")).set("typeface", "Arial")
            etree.SubElement(pPr, qn("a:buChar")).set("char", "•")
            p.space_after = Pt(gap)
            parts = it if isinstance(it, list) else [(it, {})]
            for part in parts:
                t, o = (part, {}) if isinstance(part, str) else part
                r = p.add_run()
                r.text = t
                r.font.name = FONT
                r.font.size = Pt(o.get("size", size))
                r.font.bold = o.get("bold", False)
                r.font.color.rgb = o.get("color", color)
        return tb

    def box(self, s, x, y, w, h, fill=TINT, line=None, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06, name=None):
        b = s.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
        if name:
            b.name = name
        b.fill.solid()
        b.fill.fore_color.rgb = fill
        if line is None:
            b.line.fill.background()
        else:
            b.line.color.rgb = line
            b.line.width = Pt(1)
        b.shadow.inherit = False
        st = b._element.find(qn("p:style"))
        if st is not None:
            b._element.remove(st)
        if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
            b.adjustments[0] = radius
        return b

    def chip(self, s, x, y, txt, fill=BLUE, color=WHITE, size=11, w=None):
        w = w or (0.3 + 0.11 * len(txt) * size / 11)
        b = self.box(s, x, y, w, 0.3, fill=fill, radius=0.3)
        tf = b.text_frame
        tf.word_wrap = False
        tf.margin_left = tf.margin_right = Inches(0.06)
        tf.margin_top = tf.margin_bottom = 0
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = txt.upper()
        r.font.name, r.font.size, r.font.bold, r.font.color.rgb = FONT, Pt(size), True, color
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        return b

    def notes(self, s, txt):
        s.notes_slide.notes_text_frame.text = txt

    # ---- slide frames
    def content(self, title, kicker=None, notes=None):
        s = self.p.slides.add_slide(self.blank)
        self.n += 1
        k = kicker or self.section
        if k:
            self.text(s, LM, 0.38, 8, 0.3, k.upper(), size=12, bold=True, color=BLUE)
        self.text(s, LM, 0.66, W - 2 * LM, 0.8, title, size=30, bold=True, color=INK, name="Title")
        self.text(s, LM, H - 0.42, 9, 0.25, f"Market lookup user guide · {self.built_txt}", size=10, color=MUTED)
        self.text(s, W - LM - 1, H - 0.42, 1, 0.25, str(self.n), size=10, color=MUTED, align=PP_ALIGN.RIGHT)
        if notes:
            self.notes(s, notes)
        return s

    def dark(self, title, sub=None, kicker=None, notes=None):
        s = self.p.slides.add_slide(self.blank)
        self.n += 1
        bg = s.background.fill
        bg.solid()
        bg.fore_color.rgb = NAVY
        if kicker:
            self.text(s, LM + 0.2, 2.25, 10, 0.4, kicker.upper(), size=14, bold=True, color=ICE)
        self.text(s, LM + 0.2, 2.7, W - 2 * LM - 0.4, 1.6, title, size=40, bold=True, color=WHITE, name="Title")
        if sub:
            self.text(s, LM + 0.2, 4.3, W - 2 * LM - 0.4, 1.4, sub, size=18, color=ICE)
        if notes:
            self.notes(s, notes)
        return s

    def divider(self, title, sub, notes=None):
        self.section = title
        return self.dark(title, sub, kicker=f"Part {self.part_no()}", notes=notes)

    _parts = 0

    def part_no(self):
        self._parts += 1
        return self._parts

    # ---- a table with styled header and banded rows
    def table(self, s, x, y, w, col_w, header, rows, size=12, row_h=0.4, head_fill=NAVY, cell_fill=None):
        t = s.shapes.add_table(len(rows) + 1, len(header), Inches(x), Inches(y), Inches(w), Inches(row_h * (len(rows) + 1))).table
        tot = sum(col_w)
        for i, cw in enumerate(col_w):
            t.columns[i].width = Inches(w * cw / tot)
        tblPr = t._tbl.tblPr
        for a in ("bandRow", "firstRow"):
            tblPr.set(a, "0")
        sid = tblPr.find(qn("a:tableStyleId"))
        if sid is not None:
            sid.text = "{5940675A-B579-460E-94D1-54222C63F5DA}"  # "No Style, Table Grid": no theme banding
        for r in range(len(rows) + 1):
            t.rows[r].height = Inches(row_h)
            for c in range(len(header)):
                cell = t.cell(r, c)
                val = header[c] if r == 0 else rows[r - 1][c]
                opts = {}
                if isinstance(val, tuple):
                    val, opts = val
                cell.margin_left = cell.margin_right = Inches(0.08)
                cell.margin_top = cell.margin_bottom = Inches(0.04)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.alignment = opts.get("align", PP_ALIGN.LEFT)
                run = p.add_run()
                run.text = str(val)
                run.font.name = FONT
                run.font.size = Pt(opts.get("size", size))
                run.font.bold = True if r == 0 else opts.get("bold", False)
                run.font.color.rgb = WHITE if r == 0 else opts.get("color", INK)
                cell.fill.solid()
                if r == 0:
                    cell.fill.fore_color.rgb = head_fill
                else:
                    cell.fill.fore_color.rgb = opts.get("fill") or (cell_fill or (WHITE if r % 2 else GREY))
                # thin light borders
                tcPr = cell._tc.get_or_add_tcPr()
                for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
                    ln = etree.SubElement(tcPr, qn(tag), w=str(int(Pt(0.75))))
                    sf = etree.SubElement(ln, qn("a:solidFill"))
                    etree.SubElement(sf, qn("a:srgbClr")).set("val", str(LINE))
        return t


def est_lines(txt, width_in, size, k=0.5):
    """Rough line count for wrapped Calibri text (k: average character width as a share of the font size)."""
    per_line = max(8, int(width_in * 72 / (size * k)))
    return max(1, math.ceil(len(txt) / per_line))


# --------------------------------------------------------------------------- the deck


def build(meta, page, app, examples, out):
    built = meta.get("built") or ""
    built_txt = f"data built {built} UTC" if built else f"generated {dt.date.today():%Y-%m-%d} from the code"
    d = Deck(meta, built_txt)
    M = meta["metrics"]
    has = lambda k: k in M  # noqa: E731
    lenses = meta.get("lenses") or {}
    sections = meta.get("sections") or []
    sec_of = {k: n for n, ks in sections for k in ks}
    us = examples.get("us")
    ex = [examples[i] for i in EXAMPLE if i in examples]
    missing_guide = sorted(k for ks in (ks for _, ks in sections) for k in ks if k in M and k not in GUIDE)

    # ---------------- title
    s = d.dark("How to use and read the market lookup",
               f"What every section and figure means, which ones matter most for commercial real estate, and how to "
               f"read them.\n{SITE_URL}",
               kicker="User guide",
               notes="This deck is rebuilt automatically every time the site's data is refreshed, from the site's own "
                     "metric list, so the sections and definitions always match what's on the page. "
                     f"This copy: {built_txt}.")
    d.text(s, LM + 0.2, 6.55, 10, 0.4, f"{len(M)} figures in {len(sections)} sections · {built_txt}", size=13, color=ICE)

    # ---------------- what it is
    s = d.content("A one-page first look at any US market", kicker="Start here",
                  notes="Frame it for Mike: this is a screening tool. It answers 'is the demand there and which way is "
                        "it moving', fast and for free, with every number linked to its public source. It does not "
                        "replace broker reports or CoStar for rents, vacancy and comps: the last part of the deck covers "
                        "what it can't see.")
    what = page["what"] or [("Demand", ""), ("Supply", ""), ("Pricing", ""), ("Risk", "")]
    cw = (W - 2 * LM - 0.3 * (len(what) - 1)) / max(1, len(what))
    for i, (h, body) in enumerate(what):
        x = LM + i * (cw + 0.3)
        d.box(s, x, 1.75, cw, 4.15, fill=TINT, name=f"Card {h}")
        d.text(s, x + 0.25, 1.95, cw - 0.5, 0.45, h, size=20, bold=True, color=NAVY)
        d.text(s, x + 0.25, 2.5, cw - 0.5, 3.3, body, size=14, color=INK)
    d.text(s, LM, 6.2, W - 2 * LM, 0.6,
           "Every figure is shown next to the US, carries the period it covers, and links to the public source it came from. "
           "It shows whether demand is there, not whether a deal works.", size=14, color=MUTED, italic=True)

    # ---------------- four steps
    steps = page["steps"] or [("Search", "a town, county or metro.")]
    s = d.content("Four steps: search, read, focus, compare", kicker="Start here",
                  notes="Walk through it live on Towson: type Towson, read the takeaways, click Office, then add "
                        "another market with + Compare. The link in the address bar keeps every choice, so you can "
                        "send Mike exactly what you're looking at.")
    n = len(steps)
    cw = (W - 2 * LM - 0.3 * (n - 1)) / max(1, n)
    for i, (h, body) in enumerate(steps):
        x = LM + i * (cw + 0.3)
        c = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(1.85), Inches(0.75), Inches(0.75))
        c.fill.solid()
        c.fill.fore_color.rgb = BLUE
        c.line.fill.background()
        tf = c.text_frame
        tf.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = tf.paragraphs[0].add_run()
        r.text = str(i + 1)
        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(22), True, WHITE, FONT
        d.text(s, x, 2.85, cw - 0.1, 0.5, h, size=20, bold=True, color=NAVY)
        d.text(s, x, 3.4, cw - 0.15, 2.4, body[0].upper() + body[1:] if body else "", size=15)
    tools = [t for t in page["tools"] if t]
    if tools:
        d.text(s, LM, 6.05, W - 2 * LM, 0.7,
               [[("Buttons at the top of every result: ", {"bold": True, "color": NAVY}), (" · ".join(tools), {})]], size=14, color=INK)

    # ---------------- geography
    s = d.content("Town, county or metro: what each level can show", kicker="Start here",
                  notes="This is the single most common point of confusion. Jobs, unemployment, wages and permits are "
                        "only published for counties and metros, so a town page always shows its county and metro "
                        "beside it, and the key-number cards borrow county figures and say so in brackets. Ranks are "
                        "within the same kind of place: a county is ranked against all US counties, a metro against "
                        "all metros.")
    counts = {}
    for doc in ex:
        counts[doc["level"]] = len([k for k, v in doc.get("metrics", {}).items() if v.get("value") is not None])
    levels = [
        ("Town", "place", "Census places of 5,000+ residents get their own page.",
         ["Population, income, age, education and housing from the Census survey (5-year average)",
          "Zillow rents and home values where Zillow covers the town", "CMBS loans located in the town",
          "No jobs, unemployment, wages or permits: read those from the county"]),
        ("County", "county", "The finest level for jobs and wages.",
         ["Everything a town has, plus jobs by industry (QCEW), unemployment, wages and permits",
          "Business counts, hiring rates, migration, federal leases and contracts",
          "Most counties have no monthly job survey, so job growth comes from the yearly QCEW count"]),
        ("Metro", "cbsa", "The market as tenants and investors see it.",
         ["The full set, including the monthly job survey (the most current job figure)",
          "Most data from the private sources (Zillow, Redfin, Apartment List)",
          "Micro areas (smaller labor markets) are ranked against other micro areas"]),
    ]
    cw = (W - 2 * LM - 0.6) / 3
    for i, (lab, lvl, tag, items) in enumerate(levels):
        x = LM + i * (cw + 0.3)
        d.box(s, x, 1.7, cw, 4.65, fill=TINT if i != 0 else GREY, name=f"Level {lab}")
        d.chip(s, x + 0.25, 1.9, lab)
        if lvl in counts:
            d.text(s, x + cw - 2.25, 1.9, 2.0, 0.3, f"{counts[lvl]} figures for {['Towson', 'Baltimore Co.', 'Baltimore metro'][i]}",
                   size=11, color=MUTED, align=PP_ALIGN.RIGHT)
        d.text(s, x + 0.25, 2.35, cw - 0.5, 0.5, tag, size=15, bold=True, color=NAVY)
        d.bullets(s, x + 0.25, 2.95, cw - 0.5, 3.3, items, size=14)
    d.text(s, LM, 6.55, W - 2 * LM, 0.4, "Search for a town and you get the town, its county and its metro side by side, with the US as the last column.",
           size=13, color=MUTED, italic=True)

    # ---------------- page anatomy
    s = d.content("What's on a result page, top to bottom", kicker="Start here",
                  notes="Give Mike the map of the page before any numbers. The order on the page is the order to read it in.")
    parts = [
        ("Header", "Place chips (remove with ×), '+ Add a location', related county and metro buttons, and the tools: show sources, compare to peers, copy link, CSV, print."),
        ("Takeaways", "A verdict for the chosen property type and a few plain sentences, written by fixed rules from the figures below."),
        ("Property type", "Overview, " + ", ".join(lenses) + ". Changes the key numbers and puts the most relevant sections first."),
        ("Key numbers", "Cards with the US figure, the rank and, where there's a history, a trend line. Several places: a side-by-side table too."),
        ("Sections", "Every figure, grouped: " + ", ".join(n for n, _ in sections[:4]) + " and more. Each row: value, vs US, as of, source."),
        ("Notes and limits", "Data notes for these places, and 'What this can't tell you': what's missing and where to get it."),
    ]
    for i, (h, body) in enumerate(parts):
        y = 1.7 + i * 0.83
        d.box(s, LM, y, 0.5, 0.5, fill=BLUE, radius=0.25)
        d.text(s, LM, y, 0.5, 0.5, str(i + 1), size=16, bold=True, color=WHITE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        d.text(s, LM + 0.75, y + 0.02, 2.4, 0.5, h, size=17, bold=True, color=NAVY)
        d.text(s, LM + 3.2, y + 0.04, W - 2 * LM - 3.2, 0.75, body, size=14)

    # ================= PART: reading the numbers
    d.divider("Reading the numbers", "Colors, ranks, the comparison with the US, periods and lags, and how the takeaways are written.")

    # ---------------- reading a cell
    s = d.content("Reading a figure: color, vs US, rank and 'As of'",
                  notes="These rules come straight from the page's 'How to read the numbers' panel, so they update "
                        "when that panel changes. The two things to stress: blue/orange is always from a landlord's "
                        "demand point of view, and rank 1 is always the best, even for unemployment where lower is better.")
    about = page["about"]
    y = 1.65
    left_w = 7.6
    items = about[:6]
    need = sum(0.215 * est_lines(b, left_w - 2.0, 12, 0.42) for _, b in items)
    gap = max(0.08, min(0.25, (5.15 - need) / max(1, len(items))))
    for h, body in items:
        hh = 0.215 * est_lines(body, left_w - 2.0, 12, 0.42)
        d.text(s, LM, y, 1.85, hh, h, size=13, bold=True, color=NAVY)
        d.text(s, LM + 2.0, y, left_w - 2.0, hh, body[:1].upper() + body[1:], size=12)
        y += hh + gap
    # a worked cell from the example county
    cx = LM + left_w + 0.4
    cwid = W - LM - cx
    d.box(s, cx, 1.65, cwid, 4.9, fill=GREY, name="Example rows")
    d.text(s, cx + 0.25, 1.8, cwid - 0.5, 0.35, "How it looks on the page", size=14, bold=True, color=NAVY)
    county = next((x for x in ex if x["level"] == "county"), None)
    yy = 2.3
    for k in ("unemp", "pop_g5", "med_hhi"):
        if not county or not has(k) or k not in county.get("metrics", {}):
            continue
        v = county["metrics"][k]
        u = (us or {}).get("metrics", {}).get(k, {}).get("value") if us else None
        j = judge(meta, k, v["value"], u)
        col = BLUE if j == "good" else ORANGE if j == "bad" else INK
        arrow = (" ▲" if v["value"] > (u or 0) else " ▼") if j else ""
        d.text(s, cx + 0.25, yy, cwid - 0.5, 0.3, M[k]["label"], size=12, color=MUTED)
        d.text(s, cx + 0.25, yy + 0.28, cwid - 0.5, 0.4,
               [[(fmt(meta, k, v["value"]) + arrow, {"bold": True, "color": col, "size": 18}),
                 (f"   US {fmt(meta, k, u)}" if u is not None else "", {"size": 12, "color": MUTED})]])
        bits = []
        if v.get("rank"):
            bits.append(f"rank {v['rank']:,} of {v['of']:,} counties")
        bits.append("as of " + v["period"].split(" (")[0][:30])
        d.text(s, cx + 0.25, yy + 0.66, cwid - 0.5, 0.3, " · ".join(bits), size=11, color=MUTED)
        yy += 1.2
    if county:
        d.text(s, cx + 0.25, 6.15, cwid - 0.5, 0.3, f"Example: {county['name']}", size=11, color=MUTED, italic=True)

    # ---------------- which way is better
    s = d.content("Which way is 'better': the direction behind colors and ranks",
                  notes="Every figure has a direction set in the code. Higher-is-better and lower-is-better figures "
                        "are colored and ranked. 'Depends' figures (prices, rents, sizes, supply, industry mix) are "
                        "context: a high rent is good for an owner and bad for a tenant, so the page doesn't judge it.")
    groups = {1: [], -1: [], 0: []}
    for k, m in M.items():
        if k in sec_of:
            groups[m.get("better", 0) if m.get("better", 0) in (1, -1) else 0].append(m["label"])
    cols = [(1, "Higher is better", BLUE, TINT, "Colored and ranked: rank 1 is the highest."),
            (-1, "Lower is better", ORANGE, TINT_O, "Colored and ranked: rank 1 is the lowest."),
            (0, "Depends: context only", MUTED, GREY, "Not colored or ranked: prices, rents, sizes, supply, industry mix.")]
    cw = (W - 2 * LM - 0.6) / 3
    for i, (b, h, col, fill, sub) in enumerate(cols):
        x = LM + i * (cw + 0.3)
        d.box(s, x, 1.65, cw, 4.95, fill=fill, name=f"Direction {h}")
        d.text(s, x + 0.25, 1.82, cw - 0.5, 0.5, [[(f"{len(groups[b])}", {"size": 30, "bold": True, "color": col}),
                                                   (f"  {h}", {"size": 17, "bold": True, "color": NAVY})]])
        d.text(s, x + 0.25, 2.45, cw - 0.5, 0.5, sub, size=13, color=MUTED)
        ex_labels = [re.sub(r" \(.*?\)", "", lab) for lab in groups[b]]
        pick = [lab for lab in ex_labels if len(lab) < 48][:7]
        d.bullets(s, x + 0.25, 3.05, cw - 0.5, 3.4, pick, size=13, gap=3, bullet_color=col)
    d.text(s, LM, 6.75, W - 2 * LM, 0.3, "Examples shown; the full list is in the section slides. Rate figures compare in points, levels in percent.",
           size=12, color=MUTED, italic=True)

    # ---------------- periods and lags
    rows = []
    county_or_metro = next((x for x in ex if x["level"] == "cbsa"), None) or county
    steps_here = []
    for n_, ks in sections:
        for k in ks:
            st = M.get(k, {}).get("step", "")
            if st and st not in steps_here:
                steps_here.append(st)
    for st in steps_here:
        name, cad, lag = CADENCE.get(st, (st, "", ""))
        per = ""
        if county_or_metro:
            for k, v in county_or_metro.get("metrics", {}).items():
                if M.get(k, {}).get("step") == st and v.get("period"):
                    per = re.sub(r"\s*\(.*$", "", v["period"])[:34]
                    break
        rows.append([name, cad, lag, per or "—"])
    per_page = 10
    pages = [rows[i:i + per_page] for i in range(0, len(rows), per_page)]
    for pi, chunk in enumerate(pages):
        s = d.content("Periods and lags: every figure has its own 'As of'" + (" (cont.)" if pi else ""),
                      notes="Government data lags. Annual Census and QCEW job counts are usually 9 to 18 months old; "
                            "monthly jobs, unemployment and rents are 1 to 3 months old. So a page mixes periods: always "
                            "read the 'As of' column before comparing two figures. The right-hand column is what this "
                            "build actually has for the Baltimore metro. The lags are typical, not guaranteed."
                            " When a page mixes 1-year and 5-year Census survey figures, every column switches to the "
                            "5-year figure so the comparison is fair.")
        tbl_rows = [[(r[0], {"bold": True}), r[1], r[2], r[3]] for r in chunk]
        d.table(s, LM, 1.6, W - 2 * LM, [3.4, 3.2, 3.0, 2.4], ["Source", "How often", "Typical lag", "Latest here (Baltimore metro)"],
                tbl_rows, size=12, row_h=0.44)

    # ---------------- takeaways and verdict
    s = d.content("Takeaways and the verdict: fixed rules, not advice",
                  notes="The verdict line counts how many of four inputs beat the US: two or more better and none weaker "
                        "reads 'stronger demand than the US', and so on. For rates, 'better' needs more than half a point. "
                        "The inputs are printed next to the verdict, so you can always see why it says what it says. "
                        "It is a screen, not a recommendation.")
    d.bullets(s, LM, 1.7, 5.4, 4.8, [
        "The verdict counts how many of its inputs beat the US (by more than 0.5 points for rates)",
        "2+ better and none weaker: 'stronger demand than the US'; the reverse: 'weaker'; anything else: 'mixed'",
        "Fewer than two inputs available: 'not enough data for a read'",
        "Each input is printed beside the verdict, with its value and the US value",
        "The sentences below it only restate figures on the page; nothing is added",
    ], size=15, gap=8)
    vd = app["verdict"]
    if vd:
        trows = []
        for lens_name, keys in vd.items():
            labs = []
            for alts in keys:
                k = next((a for a in alts if has(a)), alts[0])
                labs.append(re.sub(r" \(.*?\)", "", M.get(k, {}).get("label", k)))
            trows.append([(lens_name, {"bold": True}), "; ".join(labs)])
        d.text(s, 6.4, 1.62, W - LM - 6.4, 0.35, "The four inputs behind each verdict", size=14, bold=True, color=NAVY)
        d.table(s, 6.4, 2.05, W - LM - 6.4, [1.5, 4.8], ["Property type", "Inputs"], trows, size=11, row_h=0.62)

    # ================= PART: key metrics
    d.divider("The figures that matter most", "Twelve questions a CRE screen should answer first, and the figure that answers each.")
    keys = [(k, q) for k, q in KEY_METRICS if has(k)]
    for pi in range(0, len(keys), 6):
        chunk = keys[pi:pi + 6]
        s = d.content("Key figures for a CRE screen" + (f" ({pi // 6 + 1} of {math.ceil(len(keys) / 6)})" if len(keys) > 6 else ""),
                      notes="Start every new market with these. Read each one against the US and against its own "
                            "trend: a figure that is weaker than the US but improving tells a different story from one "
                            "that is strong but slowing.")
        cw = (W - 2 * LM - 0.6) / 3
        ch = 2.38
        for i, (k, q) in enumerate(chunk):
            x = LM + (i % 3) * (cw + 0.3)
            y = 1.6 + (i // 3) * (ch + 0.25)
            d.box(s, x, y, cw, ch, fill=TINT, name=f"Key {k}")
            what, read = describe(meta, k)
            d.text(s, x + 0.22, y + 0.15, cw - 0.44, 0.3, q, size=12, bold=True, color=BLUE)
            d.text(s, x + 0.22, y + 0.45, cw - 0.44, 0.55, re.sub(r" \(.*?\)", "", M[k]["label"]), size=16, bold=True, color=NAVY)
            d.text(s, x + 0.22, y + 1.0, cw - 0.44, 1.35, [what, [(read, {"color": MUTED})]], size=13)

    # ================= PART: property-type lenses
    d.divider("Property-type lenses", "Pick Office, Medical office, Retail, Industrial or Multifamily to bring the figures that matter for it to the front.")
    s = d.content("What each lens leads with",
                  notes="The lens changes three things: the key-number cards, the verdict's inputs, and the order of the "
                        "sections. Everything else stays on the page. Your choice is remembered and kept in the link.")
    trows = []
    for ln, spec in lenses.items():
        labs = [re.sub(r" \(.*?\)", "", M[k]["label"]) for k in spec.get("key", []) if has(k)][:4]
        trows.append([(ln, {"bold": True}), "; ".join(labs), ", ".join(spec.get("sections", [])[:3])])
    d.table(s, LM, 1.6, W - 2 * LM, [1.7, 6.3, 4.1], ["Lens", "First key numbers", "Sections shown first"], trows, size=12, row_h=0.8)

    for ln, spec in lenses.items():
        lead, look = LENS_NOTES.get(ln, (f"The {ln.lower()} lens leads with the figures below.", []))
        s = d.content(f"{ln}: what to look for", kicker="Property-type lenses",
                      notes=f"{lead} The key numbers on the right come from the site's own lens settings for {ln}, in "
                            "the order the page shows them.")
        d.text(s, LM, 1.6, 6.0, 0.8, lead, size=17, bold=True, color=NAVY)
        if look:
            d.bullets(s, LM, 2.55, 6.0, 4.0, look, size=15, gap=8)
        keys = [k for k in spec.get("key", []) if has(k)]
        d.box(s, 7.0, 1.6, W - LM - 7.0, 5.15, fill=GREY, name=f"{ln} key numbers")
        d.text(s, 7.25, 1.75, 5, 0.35, f"Key numbers, in page order ({len(keys)})", size=13, bold=True, color=NAVY)
        shown = keys[:14]
        sz = 12
        lh = min(0.31, 4.1 / max(1, len(shown)))
        for i, k in enumerate(shown):
            b = M[k].get("better", 0)
            dot = "▲" if b == 1 else "▼" if b == -1 else "●"
            col = BLUE if b == 1 else ORANGE if b == -1 else MUTED
            d.text(s, 7.25, 2.2 + i * lh, W - LM - 7.5, lh,
                   [[(dot + "  ", {"color": col, "size": sz - 1}), (short_label(M[k]["label"]), {})]], size=sz)
        if len(keys) > len(shown):
            d.text(s, 7.25, 2.2 + len(shown) * lh, 5, 0.3, f"and {len(keys) - len(shown)} more on the page", size=11, color=MUTED, italic=True)
        d.text(s, 7.25, 6.4, W - LM - 7.5, 0.3, "▲ higher is better   ▼ lower is better   ● context", size=11, color=MUTED)

    # ================= PART: every section
    d.divider("Every section, every figure", "What each figure is, how to read it for commercial real estate, which way is better, and where it comes from.")
    for sec, ks in sections:
        ks = [k for k in ks if has(k)]
        if not ks:
            continue
        rows = []
        for k in ks:
            what, read = describe(meta, k)
            src = re.sub(r"\s*\(.*?\)", "", M[k].get("source", ""))
            b = M[k].get("better", 0)
            rows.append([(re.sub(r" \((?!US)[^)]*\)", "", M[k]["label"]), {"bold": True}), what + " " + read,
                         (better_word(b), {"color": BLUE if b == 1 else ORANGE if b == -1 else MUTED, "bold": b != 0}), src])
        # paginate by estimated height
        colw = [3.0, 6.3, 1.0, 1.8]
        avail = 5.0
        pages, cur, used = [], [], 0.0
        for r in rows:
            lines = max(est_lines(r[0][0], colw[0] * (W - 2 * LM) / sum(colw) - 0.16, 11),
                        est_lines(r[1], colw[1] * (W - 2 * LM) / sum(colw) - 0.16, 11),
                        est_lines(r[3], colw[3] * (W - 2 * LM) / sum(colw) - 0.16, 11))
            h_ = 0.19 * lines + 0.14
            if cur and used + h_ > avail:
                pages.append(cur)
                cur, used = [], 0.0
            cur.append((r, h_))
            used += h_
        if cur:
            pages.append(cur)
        for pi, pg in enumerate(pages):
            title = sec + (f" ({pi + 1} of {len(pages)})" if len(pages) > 1 else "")
            s = d.content(title, kicker="Every section, every figure",
                          notes=f"Section '{sec}': {len(ks)} figures. On a lens other than Overview, this section may move "
                                "up or down the page, but its contents are the same.")
            t = d.table(s, LM, 1.55, W - 2 * LM, colw, ["Figure", "What it is and how to read it", "Better", "Source"],
                        [r for r, _ in pg], size=11, row_h=0.3)
            for i, (_, h_) in enumerate(pg):
                t.rows[i + 1].height = Inches(h_)

    # ---------------- CMBS
    if any(n.startswith("Securitized") for n, _ in sections):
        s = d.content("The CMBS section: loan performance on real buildings", kicker="Special sections",
                      notes="CMBS is the only free view of how actual commercial buildings are performing: occupancy, "
                            "income cover and whether the loan is being paid. It covers only loans sold into CMBS, which "
                            "is a minority of commercial debt, and skews to larger properties. Percentages are hidden "
                            "where there are fewer than 5 loans or under $25 million, because one loan would swing them; "
                            "the loans are still listed.")
        d.bullets(s, LM, 1.7, 6.2, 4.6, [
            [("Delinquent share: ", {"bold": True}), ("balance 30+ days late or past maturity. Lower is better; high can also flag buying opportunities.", {})],
            [("Debt coverage (DSCR): ", {"bold": True}), ("property income ÷ loan payment. Under 1.0x, the building doesn't cover its debt.", {})],
            [("Office and retail occupancy: ", {"bold": True}), ("averaged over CMBS-financed buildings, weighted by loan balance.", {})],
            [("Small samples: ", {"bold": True}), ("under 5 loans or $25 million, percentages are left out; the loans are still listed.", {})],
            [("Coverage: ", {"bold": True}), ("only loans sold into CMBS. Bank, life-company and agency loans aren't public.", {})],
        ], size=15, gap=10)
        d.box(s, 7.2, 1.7, W - LM - 7.2, 4.85, fill=GREY, name="Loans table")
        d.text(s, 7.45, 1.85, 5, 0.35, "The largest loans table", size=14, bold=True, color=NAVY)
        cm = (county or {}).get("cmbs") or []
        if cm:
            trows = []
            for p in cm[:5]:
                trows.append([(p.get("name") or "(unnamed)")[:26], fmt(meta, "cmbs_bal", p.get("bal")),
                              "—" if p.get("occ") is None else f"{p['occ']:.0f}%",
                              ("—" if p.get("dscr") is None else f"{p['dscr']:.2f}x", {"color": ORANGE if (p.get("dscr") or 9) < 1 else INK}),
                              (p.get("status", ""), {"color": ORANGE if re.search(r"late|not paid", p.get("status", ""), re.I) else INK})])
            d.table(s, 7.45, 2.3, W - LM - 7.7, [2.6, 1.3, 1.1, 1.0, 1.3], ["Property", "Balance", "Occ.", "DSCR", "Status"], trows, size=11, row_h=0.42)
            d.text(s, 7.45, 5.05, W - LM - 7.7, 1.3,
                   f"{county['name']}, largest loans from the latest filings. Each name links to the trust's SEC filing on the page.",
                   size=12, color=MUTED, italic=True)
        else:
            d.bullets(s, 7.45, 2.35, W - LM - 7.7, 3.5, ["Property name (links to the SEC filing), city, type, largest tenant",
                                                         "Loan balance, occupancy, debt coverage", "Payment status"], size=14)

    # ---------------- property records and vacancy proxy, when this build has them
    special = [n for n, _ in sections if "property records" in n.lower() or "HUD-USPS" in n]
    if special:
        s = d.content("Property records and the vacancy proxy", kicker="Special sections",
                      notes="Property records come from the Maryland, New Jersey and DC tax rolls, so they only appear "
                            "for places in those states. Building size and price per square foot are on Maryland's roll "
                            "only. The HUD-USPS vacancy proxy appears once the quarterly tract files are added to the "
                            "repository; it isn't published for towns.")
        items = []
        if any("property records" in n.lower() for n in special):
            items += [[("Tax-roll records (MD, NJ, DC): ", {"bold": True}), ("counts and size of the commercial stock, age, sales volume and, in MD, price per square foot by type.", {})],
                      [("Largest sales table: ", {"bold": True}), ("the biggest recorded sales of the last 24 months; a multi-parcel sale is shown once.", {})],
                      [("Price per square foot by year: ", {"bold": True}), ("Maryland, buildings of 2,000+ sq ft, at least 3 sales a year. Older years undercount buildings that resold.", {})]]
        if any("HUD-USPS" in n for n in special):
            items += [[("Business-address vacancy (HUD-USPS): ", {"bold": True}), ("share of business addresses with no mail collected for 90+ days, the closest free proxy for commercial vacancy. Counties and metros only.", {})]]
        d.bullets(s, LM, 1.7, W - 2 * LM, 4.8, items, size=16, gap=12)

    # ================= PART: comparing and sharing
    d.divider("Compare, share and export", "Side-by-side markets, peers, links, CSV and PDF.")
    s = d.content("Comparing markets and taking the numbers with you",
                  notes="For Mike's markets: put Towson next to the other submarket counties, or a Carolinas county "
                        "next to its metro and the US. 'Compare to peers' adds three places of similar size and office "
                        "mix, preferring the same region. The CSV holds every figure with its period and source link, "
                        "ready for Excel.")
    tiles = [
        ("+ Compare", "In the search list, '+ Compare' adds a place as a new column instead of replacing the page. Remove one with ×."),
        ("Compare to peers", "Adds three similar places: closest population and office-job share, same region preferred."),
        ("Side by side", "With several places, the key numbers become one table, colored blue or orange against the US."),
        ("Copy link", "The link keeps the places and the property type, so a colleague sees exactly the same page."),
        ("Download CSV", "Every figure for every column, with its period and source, for Excel."),
        ("Print / PDF", "A clean printout of the page for a memo or IC pack."),
    ]
    cw = (W - 2 * LM - 0.6) / 3
    for i, (h, body) in enumerate(tiles):
        x = LM + (i % 3) * (cw + 0.3)
        y = 1.65 + (i // 3) * 2.5
        d.box(s, x, y, cw, 2.25, fill=TINT, name=f"Tool {h}")
        d.text(s, x + 0.25, y + 0.2, cw - 0.5, 0.45, h, size=18, bold=True, color=NAVY)
        d.text(s, x + 0.25, y + 0.75, cw - 0.5, 1.4, body, size=14)

    # ---------------- worked example
    if len(ex) >= 2 and us:
        cols_docs = ex + [us]
        names = []
        for doc in cols_docs:
            nm = doc["name"]
            names.append("US" if doc["level"] == "us" else re.split(r"[-,]", nm)[0] + " metro" if doc["level"] == "cbsa"
                         else re.sub(r" (CDP|city|town)(?=,)", "", nm).split(",")[0])
        s = d.content(f"Worked example: {names[0]}, its county and metro", kicker="Compare, share and export",
                      notes="Read across each row: the town, then its county, metro and the US. Blue means better than "
                            "the US for a landlord's demand case, orange weaker. A dash in the town column means the figure "
                            "isn't published for towns: use the county. Numbers are from the latest build.")
        want = ["pop_g5", "net_mig_per1k", "med_hhi", "inc_g5_real", "job_g1", "job_g1_annual", "office_jobs_g5", "unemp",
                "zori_g1", "permits_per_new_hh"]
        trows = []
        for k in want:
            if not has(k) or not any(k in doc.get("metrics", {}) for doc in cols_docs):
                continue
            row = [(re.sub(r" \(.*?\)", "", M[k]["label"]), {"bold": True})]
            uval = us.get("metrics", {}).get(k, {}).get("value")
            for doc in cols_docs:
                v = doc.get("metrics", {}).get(k, {}).get("value")
                j = judge(meta, k, v, uval) if doc is not us else ""
                row.append((fmt(meta, k, v), {"align": PP_ALIGN.RIGHT, "bold": bool(j),
                                              "color": BLUE if j == "good" else ORANGE if j == "bad" else INK}))
            trows.append(row)
        d.table(s, LM, 1.6, 7.6, [3.2] + [1.2] * len(cols_docs), ["Figure"] + names, trows[:9], size=12, row_h=0.45)
        # a native chart of growth figures
        cats = [k for k in ("pop_g5", "inc_g5_real", "zori_g1") if has(k) and all(doc.get("metrics", {}).get(k, {}).get("value") is not None for doc in cols_docs)]
        if cats:
            cd = CategoryChartData()
            cd.categories = [re.sub(r" \(.*?\)|, about 5 years|, 5 years|, 12 months", "", M[k]["label"]).replace("Real median household income growth", "Real income growth").replace("Typical asking rent change", "Asking rent change") for k in cats]
            for nm, doc in zip(names, cols_docs):
                cd.add_series(nm, [round(doc["metrics"][k]["value"], 1) for k in cats])
            gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(8.5), Inches(1.6), Inches(W - LM - 8.5), Inches(4.9), cd)
            ch = gf.chart
            ch.has_legend = True
            ch.legend.position = XL_LEGEND_POSITION.BOTTOM
            ch.legend.include_in_layout = False
            ch.legend.font.size = Pt(11)
            ch.legend.font.name = FONT
            ch.has_title = True
            ch.chart_title.text_frame.text = "Growth, % (same periods as the table)"
            tr = ch.chart_title.text_frame.paragraphs[0].runs[0]
            tr.font.size, tr.font.bold, tr.font.name, tr.font.color.rgb = Pt(13), True, FONT, NAVY
            palette = [BLUE, RGBColor(0x6F, 0xA8, 0xDC), NAVY, RGBColor(0xA8, 0xA8, 0xA2)]
            plot = ch.plots[0]
            plot.gap_width = 60
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.number_format = '0.0'
            dl.number_format_is_linked = False
            dl.position = XL_LABEL_POSITION.OUTSIDE_END
            dl.font.size, dl.font.name, dl.font.color.rgb = Pt(10), FONT, MUTED
            for i, ser in enumerate(plot.series):
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = palette[i % len(palette)]
            from pptx.enum.chart import XL_TICK_LABEL_POSITION
            ch.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
            ch.category_axis.tick_labels.font.size = Pt(11)
            ch.category_axis.tick_labels.font.name = FONT
            ch.category_axis.tick_labels.font.color.rgb = MUTED
            ch.category_axis.format.line.color.rgb = LINE
            va = ch.value_axis
            va.has_major_gridlines = True
            va.major_gridlines.format.line.color.rgb = LINE
            va.tick_labels.font.size = Pt(10)
            va.tick_labels.font.name = FONT
            va.tick_labels.font.color.rgb = MUTED
            va.format.line.fill.background()
        d.text(s, LM, 6.55, 7.6, 0.4, "Blue: better than the US. Orange: weaker. '—': not published at that level.", size=12, color=MUTED, italic=True)

    # ================= PART: limits
    d.divider("Limits, and a way to use it", "What free public data can't tell you, and a routine for screening a new market.")
    blind = meta.get("blind_spots") or []
    for pi in range(0, len(blind), 5):
        chunk = blind[pi:pi + 5]
        s = d.content("What this can't tell you, and where to get it" + (f" ({pi // 5 + 1} of {math.ceil(len(blind) / 5)})" if len(blind) > 5 else ""),
                      notes="This list is the page's own 'What this can't tell you' panel. Be upfront with Mike: asking "
                            "rents, vacancy, absorption, comps and cap rates for office, retail and industrial are not in "
                            "free public data. The tool tells you where to look for each.")
        trows = [[(b["item"], {"bold": True}), b["where"]] for b in chunk]
        t = d.table(s, LM, 1.6, W - 2 * LM, [4.0, 8.1], ["Missing", "Where to get it"], trows, size=12, row_h=0.4)
        for i, b in enumerate(chunk):
            t.rows[i + 1].height = Inches(0.2 * max(est_lines(b["item"], 3.9, 12), est_lines(b["where"], 7.9, 12)) + 0.2)

    s = d.content("A ten-minute screen for a new market", kicker="Limits, and a way to use it",
                  notes="A routine you can follow every time. Steps 1 to 4 take a few minutes on the site; step 5 is where "
                        "the paid and broker sources come in for the deal-level numbers.")
    flow = [
        ("Search", "the town or county; keep the county and metro columns beside it."),
        ("Read the verdict", "for the property type you care about, then its inputs."),
        ("Check direction", "growth vs the US, and the latest year vs the 5-year trend (momentum)."),
        ("Check risk", "unemployment trend, one-industry and federal exposure, CMBS distress."),
        ("Fill the gaps", "rents, vacancy and comps from broker reports or CoStar; confirm key figures at the source link."),
    ]
    for i, (h, body) in enumerate(flow):
        x = LM + i * ((W - 2 * LM) / len(flow))
        wcol = (W - 2 * LM) / len(flow) - 0.25
        d.box(s, x, 1.9, wcol, 3.6, fill=TINT if i < 4 else TINT_O, name=f"Step {i + 1}")
        d.text(s, x + 0.2, 2.05, wcol - 0.4, 0.7, str(i + 1), size=34, bold=True, color=BLUE if i < 4 else ORANGE)
        d.text(s, x + 0.2, 2.85, wcol - 0.4, 0.5, h, size=17, bold=True, color=NAVY)
        d.text(s, x + 0.2, 3.4, wcol - 0.4, 2.0, body[0].upper() + body[1:], size=15)
    d.text(s, LM, 6.15, W - 2 * LM, 0.5, "Copy the link or download the CSV to keep the screen with the deal file.", size=14, color=MUTED, italic=True)

    # ---------------- close
    d.dark("This guide updates itself",
           "It is rebuilt from the site's own metric list every time the data refreshes. Download the latest copy from the "
           f"link on the site's home page.\n{SITE_URL}", kicker="Market lookup",
           notes=f"Built {built_txt}.")

    out.parent.mkdir(parents=True, exist_ok=True)
    d.p.core_properties.title = "Market lookup user guide"
    d.p.core_properties.author = "Market lookup"
    d.p.save(out)
    return d.n, missing_guide


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(SITE / "data"), help="folder with meta.json and loc/ (default: site/data)")
    ap.add_argument("--from-code", action="store_true", help="take sections, lenses and metrics from the code, not meta.json")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    data = Path(a.data)
    if a.from_code or not (data / "meta.json").exists():
        meta = meta_from_code()
    else:
        meta = json.loads((data / "meta.json").read_text(encoding="utf-8"))
    examples = {}
    for lid in EXAMPLE + ["us"]:
        f = data / "loc" / f"{lid}.json"
        if f.exists():
            examples[lid] = json.loads(f.read_text(encoding="utf-8"))
    page = read_page_text(SITE / "index.html")
    app = read_app_rules(SITE / "app.js")
    n, missing = build(meta, page, app, examples, Path(a.out))
    print(f"User guide: {n} slides written to {a.out}")
    if missing:
        print("User guide: these figures have no plain-English entry in guide_deck.GUIDE yet (described from their label): "
              + ", ".join(missing))


if __name__ == "__main__":
    main()
