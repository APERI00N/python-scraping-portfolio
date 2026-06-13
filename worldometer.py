import asyncio
import csv
import logging
import re
from datetime import date
from playwright.async_api import (
    async_playwright,
    TimeoutError as playwright_timeout_error,
    expect as playwright_expect,
)

# ── LOGGING SETUP ──────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("scraper_log.txt", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)


# ── CSV SAVE ───────────────────────────────────────────────────────────────────
def export_to_csv(data, file_name):
    try:
        if not data:
            logger.warning("export_to_csv called with empty list — nothing saved")
            return

        if isinstance(data, list):
            with open(file_name, "w", newline="", encoding="utf-8") as f:
                dict_writer = csv.DictWriter(f, fieldnames=data[0].keys())
                dict_writer.writeheader()
                dict_writer.writerows(data)
            logger.info(f"CSV saved — {len(data)} rows — file: {file_name}")
        else:
            logger.error(
                f"export_to_csv() function expect an list but {type(data)} was given"
            )
            return
    except Exception as e:
        logger.error(f"export_to_csv() throw an unexpected error: -> \n{e}")


# ── CLEANING DATA TO NUMBER ───────────────────────────────────────────────────────────────────
def to_integer(data):
    try:
        if isinstance(data, str):
            if re.search(r"\d", data):
                raw_data = re.findall(r"\d+", data)
                clean_data = int("".join(raw_data))
                logger.debug(f"raw_data: '{data}' |  clean integer → {clean_data}")
                return clean_data
            else:
                logger.warning(f"({data}) has no digit to clean")
                return 0
        else:
            logger.error(f"can't clean {type(data)} data")
            return
    except Exception as e:
        logger.error(f"to_integer() function throw am unexpected error: -> \n{e}")


async def extract_int_from_element(element, name, retry=3, wait=5):

    for attempt in range(retry):
        try:
            pattern = re.compile(r"\d")
            await playwright_expect(element).to_have_text(pattern, timeout=1000)
            raw_data = await element.inner_text()
            clean_data = to_integer(raw_data)
            logger.info(f"{name} is -> {raw_data}")
            return clean_data

        except Exception as e:
            if (attempt + 1) == retry:
                logger.error(
                    f"{attempt + 1}/{retry} attempt Failed to fetch data for {name}"
                )

                logger.error(
                    f"extract_int_from_element() function encounter unexpected error: -> \n{e}"
                )
                return "N/A"
            logger.warning(
                f"Trying to fetch data for {name} attempt {attempt + 1}/{retry}"
            )
            await asyncio.sleep(wait)


async def fetch_worldometer_data(browser, url, retry=3):
    context = None
    for attempt in range(retry):
        data = []
        try:
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(url, wait_until="load")
            elements_container = page.locator(".mb-8").first

            element_population = elements_container.locator(".rts-counter").nth(0)
            births_element = elements_container.locator(".rts-counter").nth(2)
            deaths_element = elements_container.locator(".rts-counter").nth(4)
            population_growth_element = elements_container.locator(".rts-counter").nth(
                6
            )

            current_world_population = await extract_int_from_element(
                element_population, "current_world_population"
            )
            births_today = await extract_int_from_element(
                births_element, "births_today"
            )
            deaths_today = await extract_int_from_element(
                deaths_element, "deaths_today"
            )
            net_population_growth_today = await extract_int_from_element(
                population_growth_element, "net_population_growth_today"
            )

            data = [
                {
                    "current_world_population": current_world_population,
                    "births_today": births_today,
                    "deaths_today": deaths_today,
                    "net_population_growth_today": net_population_growth_today,
                }
            ]
            return data

        except playwright_timeout_error:
            if (attempt + 1) == retry:
                logger.error(f"{attempt + 1}/{retry} attempt Failed to fetch data")
                return None

            wait = 2 ** (attempt + 1)
            logger.warning(
                f"Trying to fetch data attempt {attempt + 1}/{retry} wait for {wait}s"
            )
            await asyncio.sleep(wait)

        except Exception as e:
            logger.error(
                f"fetch_worldometer_data() function encounter an unexpected error: -> \n{e}"
            )
            return None

        finally:
            if context:
                await context.close()
            context = None


async def main():
    browser = None
    all_ok = True
    worldometer_data = []
    file_name = f"worldometers_stats_{date.today()}.csv"
    url = "https://www.worldometers.info/"
    async with async_playwright() as p:
        try:
            logger.info("=" * 70)
            logger.info("SCRAPER STARTED")
            logger.info(f"Target page {url}")
            logger.info("=" * 70)

            browser = await p.chromium.launch()
            data = await fetch_worldometer_data(browser, url)
            if data:
                worldometer_data.extend(data)
                logger.info(f"Successfully scraped {len(data)} rows")
                for key, value in data[0].items():
                    if value == "N/A":
                        all_ok = False
            else:
                logger.error("fetch_worldometer_data returned no data")

        except Exception as e:
            logger.critical(
                f"A very fatal error encounter in main() function error: -> \n{e}"
            )
        finally:
            if browser:
                await browser.close()
                logger.info("Browser closed")
            logger.info("=" * 70)
            logger.info("SCRAPER END")
            logger.info("=" * 70)
            logger.info("_" * 70)
            logger.info("FINAL SUMMARY")

            if worldometer_data:
                row = worldometer_data[0]
                logger.info(
                    f"World population      : {row['current_world_population']:,}"
                )
                logger.info(f"Births today          : {row['births_today']:,}")
                logger.info(f"Deaths today          : {row['deaths_today']:,}")
                logger.info(
                    f"Net population growth : {row['net_population_growth_today']:,}"
                )
            if all_ok:
                logger.info("Scraping is successful ")
            else:
                logger.error("Scraping is unsuccessful")
            export_to_csv(worldometer_data, file_name)


asyncio.run(main())


# Project 1.3 — Portfolio Description

# "Built a Worldometers live statistics scraper using async Playwright"
# " that extracts four real-time global counters — current world population, births today, deaths today, and net population growth today."
# " Handles animated counter elements using Playwright's expect API to verify digit presence before reading, with a per-element retry loop and configurable wait time."
# " Implements page-level exponential backoff retry logic, graceful failure detection across all four fields, and structured logging to both terminal and file with timestamped output."
# " Delivers a single-row timestamped CSV snapshot alongside a complete scraper log file."
