import asyncio
import csv
import logging
import random
from datetime import date
from playwright_stealth import Stealth
from playwright.async_api import (
    async_playwright,
    TimeoutError as playwright_timeout_error,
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
def export_to_csv(data, file_name="unknown.csv"):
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


# ── ELEMENT EXTRACTOR ──────────────────────────────────────────────────────────
async def get_element_value(element, name=None):
    try:
        if await element.count() > 0:
            if name == "categories":
                raw_data = await element.all_inner_texts()
                return ", ".join(raw_data)
            elif name == "website_link":
                return await element.get_attribute("href")
            else:
                raw = await element.inner_text()
                return " ".join(raw.split())
        logger.debug(f"Element not found for field: {name}")
        return None
    except Exception as e:
        logger.error(f"get_element_value() threw unexpected error on '{name}': {e}")
        return None


# ── PAGE SCRAPER ───────────────────────────────────────────────────────────────


async def scrape_page(browser, url, semaphore, retry=3):
    async with semaphore:
        context = None
        for attempt in range(retry):
            scraped_page_data = []
            try:
                context = await browser.new_context()
                page = await context.new_page()
                await page.goto(url, wait_until="load")

                elements_container = await page.locator(".result").all()
                logger.info(f"Page [ {url} ] — found {len(elements_container)} results")

                for element in elements_container:
                    hotel_name = await get_element_value(
                        element.locator(".business-name"), "hotel_name"
                    )
                    phone_number = await get_element_value(
                        element.locator(".phone"), "phone_number"
                    )
                    address = await get_element_value(
                        element.locator(".adr"), "address"
                    )
                    categories = await get_element_value(
                        element.locator(".categories a"), "categories"
                    )
                    website_link = await get_element_value(
                        element.locator(".links :first-child"), "website_link"
                    )

                    business_data = {
                        "hotel_name": hotel_name,
                        "phone_number": phone_number,
                        "address": address,
                        "categories": categories,
                        "website_link": website_link,
                        "url": url,
                    }

                    for key, value in business_data.items():
                        if key == "url":
                            continue
                        if not value:
                            logger.warning(
                                f"Page [ {url} ] — {hotel_name} — missing field: {key}"
                            )

                    scraped_page_data.append(business_data)

                return scraped_page_data

            except playwright_timeout_error:
                if (attempt + 1) == retry:
                    logger.error(
                        f"All {retry} attempts exhausted — cannot load page [ {url} ]"
                    )
                    return []
                wait_time = 2 ** (attempt + 1)
                logger.warning(
                    f"Timeout on attempt {attempt + 1}/{retry} — retrying in {wait_time}s"
                )
                await asyncio.sleep(wait_time)

            except Exception as e:
                logger.error(f"scrape_page() threw unexpected error: {e}")
                return []

            finally:
                if context:
                    await context.close()
                context = None
                delay = random.uniform(2, 10)
                logger.info(f"Waiting {delay:.1f}s before next request...")
                await asyncio.sleep(delay)


# ── MAIN ───────────────────────────────────────────────────────────────────────
async def main():

    urls = ["https://www.yellowpages.com/los-angeles-ca/hotels/"] + [
        f"https://www.yellowpages.com/los-angeles-ca/hotels/?page={i}"
        for i in range(2, 15)
    ]

    file_name = f"yellowpages_hotels_data_{date.today()}.csv"
    browser = None
    gathered_result_storage = []
    successful_urls = set()
    failed_urls = []

    logger.info("=" * 70)
    logger.info("SCRAPER STARTED")
    logger.info(f"Targeting {len(urls)} pages")
    logger.info("=" * 70)

    try:
        async with Stealth().use_async(async_playwright()) as p:
            browser = await p.chromium.launch()
            semaphore = asyncio.Semaphore(1)
            coroutines = [scrape_page(browser, url, semaphore) for url in urls]
            gathered_result = await asyncio.gather(*coroutines)

            for result in gathered_result:
                if result:
                    gathered_result_storage.extend(result)
                    logger.info(
                        f"Page [ {result[0]['url']} ] — {len(result)} rows collected"
                    )

            successful_urls = {row["url"] for row in gathered_result_storage}
            failed_urls = [url for url in urls if url not in successful_urls]

    except Exception as e:
        logger.critical(f"Unrecoverable error in main(): {e}")

    finally:
        if browser:
            await browser.close()
            logger.info("Browser closed")
        export_to_csv(gathered_result_storage, file_name)
        logger.info("-" * 70)
        logger.info("FINAL SUMMARY")
        logger.info(f"Total pages targeted  : {len(urls)}")
        logger.info(f"Total rows collected  : {len(gathered_result_storage)}")
        logger.info(f"Successful pages      : {len(successful_urls)}")
        logger.info(f"Failed pages          : {len(failed_urls)}")
        logger.info(f"Output file           : {file_name}")
        logger.info("-" * 70)


asyncio.run(main())


# Project 2.1 — Yellow Pages

# "Built a Yellow Pages business directory scraper using async Playwright with playwright-stealth
# that extracts hotel name, phone number, address, categories, and website link across 14 pages of Los Angeles hotel listings.
# Collects 421 rows of business data. Handles missing fields per business with named warnings identifying exactly which business lost which field.
# Implements random delay between requests using random.uniform to avoid soft rate limiting, sequential execution via semaphore=1,
# and full structured logging to both terminal and file. Delivers timestamped CSV output alongside a complete scraper log file.
