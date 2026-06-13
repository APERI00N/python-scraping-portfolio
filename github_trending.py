import asyncio
import csv
import logging
import re
from datetime import date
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


# ── CLEANING DATA TO NUMBER ───────────────────────────────────────────────────────────────────


def clean_number(data: str) -> int:
    try:
        if isinstance(data, str):
            if re.search(r"\d", data):
                raw_data = re.findall(r"\d+", data)
                clean_data = int("".join(raw_data))
                logger.debug(f"clean_number: '{data}' → {clean_data}")
                return clean_data
            else:
                logger.warning(f"({data}) has no digit to clean")
                return 0
        else:
            logger.error(
                f"clean_number() function expect list but {type(data)} was given"
            )
            return
    except Exception as e:
        logger.error(f"clean_number() function throw am unexpected error: {e}")


# ── CSV SAVE ───────────────────────────────────────────────────────────────────


def save_csv_data(data: list[dict], file_name: str) -> None:
    try:
        if not data:
            logger.warning(
                "save_csv_data() function called with empty  data — nothing saved"
            )
            return

        if isinstance(data, list):
            with open(file_name, "w", newline="", encoding="utf-8") as f:
                dict_writer = csv.DictWriter(f, fieldnames=data[0].keys())
                dict_writer.writeheader()
                dict_writer.writerows(data)
            logger.info(f"CSV saved — {len(data)} rows —> file: {file_name}")
        else:
            logger.error(
                f"save_csv_data() function expect an list but {type(data)} was given"
            )
            return
    except Exception as e:
        logger.error(f"save_csv_data() throw an unexpected error: {e}")


# ── SCRAPE DATA FROM ELEMENT ───────────────────────────────────────────────────────────────────


async def get_repo_data(box, selector: str, key: str) -> str | None:

    try:
        element = box.locator(selector)
        if await element.count() > 0:
            return await element.first.inner_text()
        else:
            element = box.locator("h2 > a")
            if await element.count() > 0:
                raw_repo_name = await element.inner_text()
                repo_name = "".join(raw_repo_name.split()) if raw_repo_name else "N/A"
                logger.warning(f"{key} is missing from repo name: {repo_name} ")
            return None
    except Exception as e:
        logger.error(
            f"get_repo_data() function encounter an unexpected error: ==>> {e}"
        )
        return None


# ── NAVIGATE PAGE AND HANDLE ELEMENTS ──────────────────────────────────────────────────────────


async def get_github_trending(browser, url: str, retry=3) -> list[dict] | None:
    context = None
    for attempt in range(retry):
        all_repo_data = []
        try:
            logger.info(f"Start to — loading page: -> {url}")
            context = await browser.new_context()
            page = await context.new_page()

            await page.goto(url, wait_until="networkidle")
            logger.info(f"Page: {url} loaded successfully.")
            all_element_boxes = await page.locator(".Box-row").all()
            logger.info(f"Found {len(all_element_boxes)} repository entries.")

            for box in all_element_boxes:
                raw_repo_name = await get_repo_data(box, "h2 > a", "repo name")
                repo_name = "".join(raw_repo_name.split())

                programming_language = await get_repo_data(
                    box, "span[itemprop='programmingLanguage']", "Programming language"
                )

                stars_today_raw = await get_repo_data(
                    box, ".d-inline-block.float-sm-right", "stars_today"
                )
                stars_today = clean_number(stars_today_raw)

                total_stars_raw = await get_repo_data(
                    box, ".tmp-mr-3.Link.Link--muted.d-inline-block", "total_stars"
                )
                total_stars = clean_number(total_stars_raw)

                description = await get_repo_data(
                    box, ".col-9.color-fg-muted.my-1.tmp-pr-4", "description"
                )

                repo_box_data = {
                    "repo_name": repo_name,
                    "programming_language": programming_language,
                    "stars_today": stars_today,
                    "total_stars": total_stars,
                    "description": description,
                }
                all_repo_data.append(repo_box_data)

                logger.debug(f"successfully scraped data -> :{repo_box_data}")
                logger.info(
                    f"Successfully scraped data from {repo_box_data['repo_name']}"
                )

            if len(all_element_boxes) == len(all_repo_data):
                logger.info(
                    f"Successfully scraped all repo data from the page: -> {url}"
                )
            else:
                logger.warning(
                    f"In page: -> {url} {len(all_element_boxes) - len(all_repo_data)} repo data missing"
                )

            return all_repo_data

        except playwright_timeout_error:
            if (attempt + 1) == retry:
                logger.error(
                    f"All {attempt + 1}/{retry} attempt failed on page: -> {url}"
                )
                return all_repo_data

            wait = 2 ** (attempt + 1)
            logger.warning(
                f"Timeout on attempt {attempt + 1}/{retry}. Retrying in {wait} s..."
            )
            await asyncio.sleep(wait)

        except Exception as e:
            logger.error(
                f"get_github_trending() function encounter an unexpected error: ==>> {e}"
            )
            return all_repo_data

        finally:
            if context:
                await context.close()
                logger.debug("Browser context closed.")
            context = None


# ── LAUNCH BROWSER AND HANDLE MAIN TASK ─────────────────────────────────────────────────


async def main():
    file_name = f"GitHub_Trending_{date.today()}.csv"
    github_trending_data = []
    browser = None

    logger.info("=" * 70)
    logger.info("SCRAPER STARTED")
    logger.info("=" * 70)
    logger.info("Targeting page: -> https://github.com/trending/")
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            url = "https://github.com/trending/"
            data = await get_github_trending(browser, url)

            if data:
                github_trending_data.extend(data)
                logger.info(f"Successfully scraped {len(data)} rows of repo data")
            else:
                logger.error("Page came as blank")

    except Exception as e:
        logger.critical(f"Fatal error in main() function error: -> {e}")

    finally:
        if browser:
            await browser.close()
            logger.info("=" * 70)
            logger.info("Scraper finished.")
            logger.info("=" * 70)

        save_csv_data(github_trending_data, file_name)

        logger.info("-" * 70)
        logger.info("FINAL SUMMARY")
        logger.info(f"Total repo rows       : {len(github_trending_data)}")
        logger.info(f"Output file       : {file_name}")
        logger.info("-" * 70)


asyncio.run(main())


# Project 1.2 — Portfolio Description

# "Built a GitHub Trending scraper using async Playwright that extracts repository"
# " name, programming language, daily stars, total stars, and description from a single-page dynamic load. "
# "Handles missing fields gracefully across all 25 repositories with contextual warnings that identify exactly which repository lost which field."
# " Cleans raw inner text into client-ready format, resets data on every retry attempt to prevent duplicate rows,"
# " and saves timestamped CSV output alongside a complete log file. "
# "Built with production-standard error recovery, context isolation, exponential backoff retry logic, structured logging to both terminal and file, "
# "and full type hints throughout."
