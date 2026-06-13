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
def clean_number(data):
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
            logger.error(f"can't clean {type(data)} data")
            return
    except Exception as e:
        logger.error(f"clean_number() function throw am unexpected error: {e}")


# ── CSV SAVE ───────────────────────────────────────────────────────────────────
def save_csv_data(data, file_name):
    try:
        if not data:
            logger.warning("save_csv_data called with empty list — nothing saved")
            return

        if isinstance(data, list):
            with open(file_name, "w", newline="", encoding="utf-8") as f:
                dict_writer = csv.DictWriter(f, fieldnames=data[0].keys())
                dict_writer.writeheader()
                dict_writer.writerows(data)
            logger.info(f"CSV saved — {len(data)} rows — file: {file_name}")
        else:
            logger.error(
                f"save_csv_data() function expect an list but {type(data)} was given"
            )
            return
    except Exception as e:
        logger.error(f"save_csv_data() throw an unexpected error: {e}")


# ── STORY ELEMENT HANDLER ───────────────────────────────────────────────────────────────────
async def get_news_data(title, subtext, url):
    try:
        news_rank_raw = await title.locator(".rank").inner_text()
        news_rank = clean_number(news_rank_raw)

        news_title = await title.locator(".titleline > a").inner_text()

        points_raw = await subtext.locator(".score").inner_text()
        score = clean_number(points_raw)

        comments_el = subtext.locator(".age :last-child")
        await comments_el.wait_for(state="visible", timeout=10000)

        comments_raw = await subtext.locator(".age :last-child").inner_text()

        number_of_comments = clean_number(comments_raw)

        post_by = await subtext.locator("a.hnuser").inner_text()

        link = await title.locator(".titleline > a").get_attribute("href")

        news_row_data = {
            "news_rank": news_rank,
            "title": news_title,
            "score": score,
            "number_of_comments": number_of_comments,
            "post_by": post_by,
            "link": link,
            "url": url,
        }
        logger.info(
            f"Scraped rank #{news_rank} — '{news_title}' — {score} pts — {number_of_comments} comments"
        )
        return news_row_data

    except playwright_timeout_error:
        try:
            news_rank = int((await title.locator(".rank").inner_text()).strip("."))

            news_title = await title.locator(".titleline > a").inner_text()

            link = await title.locator(".titleline > a").get_attribute("href")

            news_row_data = {
                "news_rank": news_rank,
                "title": news_title,
                "score": None,
                "number_of_comments": None,
                "post_by": None,
                "link": link,
                "url": url,
            }
            logger.warning(
                f"Page | {url} | Rank #{news_rank} ('{news_title}') has no score/comments — skipping"
            )
            return news_row_data

        except Exception:
            logger.error(f"Page | {url} | Failed to extract any data from a row")
            return {
                "news_rank": None,
                "title": None,
                "score": None,
                "number_of_comments": None,
                "post_by": None,
                "link": None,
                "url": url,
            }


# ── PAGE HANDLER ───────────────────────────────────────────────────────────────────
async def get_page_data(browser, url, semaphore, retry=4):
    final_page_data = []
    context = None
    async with semaphore:
        for attempt in range(retry):
            context = await browser.new_context()
            page = await context.new_page()

            try:
                logger.info(f"Fetching page: {url}")
                await page.goto(url, timeout=15000)
                all_news_elements = await page.locator(".athing").all()
                subtext_elements = await page.locator(".subtext").all()
                logger.debug(f"{url} | Found {len(all_news_elements)} story elements")

                for title, subtext in zip(all_news_elements, subtext_elements):
                    news_data = await get_news_data(title, subtext, url)
                    final_page_data.append(news_data)

                if (
                    len(final_page_data) == len(all_news_elements)
                    and len(all_news_elements) > 0
                ):
                    logger.info(
                        f"{url} | Collected {len(final_page_data)} stories successfully"
                    )
                    return final_page_data
                else:
                    logger.error(
                        f"page | {url} | out of {len(all_news_elements)} stories {len(final_page_data)} stories collected on attempt {attempt + 1} retrying..."
                    )
                    raise playwright_timeout_error("empty page — retrying")

            except playwright_timeout_error:
                if attempt + 1 == retry:
                    logger.error(
                        f"{url} | All {attempt + 1}/{retry} attempts failed due to timeout — returning empty page"
                    )
                    return []

                wait_time = 2 ** (attempt + 1)
                logger.warning(
                    f"Timeout on | {url} | — attempt {attempt + 1}/{retry}, retrying in {wait_time}s"
                )
                await asyncio.sleep(wait_time)

            except Exception as e:
                logger.exception(
                    f"{url} | Attempt {attempt + 1} raised an unexpected error: | {e} |"
                )
                return []

            finally:
                if context:
                    await context.close()

                context = None


# ── MAIN  TASK HANDLER ───────────────────────────────────────────────────────────────────
async def main():
    file_name = f"Hacker_news_{date.today()}.csv"
    all_pages_data = []
    urls = ["https://news.ycombinator.com/"] + [
        f"https://news.ycombinator.com/?p={i}" for i in range(2, 25)
    ]
    successful_url = []
    failed_url = []

    logger.info("=" * 70)
    logger.info("SCRAPER STARTED")
    logger.info(f"Targeting {len(urls)} pages")
    logger.info("=" * 70)

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        semaphore = asyncio.Semaphore(5)
        coroutines = [get_page_data(browser, url, semaphore) for url in urls]
        try:
            scraped_pages = await asyncio.gather(*coroutines)
            for page in scraped_pages:
                if isinstance(page, list):
                    all_pages_data += page

                else:
                    logger.error(f"Page | {page['url']} | came as blank []")

            successful_url = {row["url"] for row in all_pages_data if row["news_rank"]}
            failed_url = set(urls) - successful_url

        except Exception as e:
            logger.critical(f"An unexpected error:  ==> ({e})")

        finally:
            save_csv_data(all_pages_data, file_name)
            if browser:
                await browser.close()
                logger.info("=" * 70)
                logger.info("Browser closed")
                logger.info("=" * 70)

            logger.info("-" * 70)
            logger.info("FINAL SUMMARY")
            logger.info(f"Total Pages       : {len(urls)}")
            logger.info(f"Total rows        : {len(all_pages_data)}")
            logger.info(f"Successful pages  : {len(successful_url)}")
            logger.info(f"Failed pages      : {len(failed_url)}")
            logger.info(f"Output file       : {file_name}")
            logger.info("-" * 70)


asyncio.run(main())

# Project 1.1 — Portfolio Description
# Now we write it together. Here is your official writeup:

# "Built an async Hacker News scraper using Playwright that collects 720 stories across 24 pages concurrently with a semaphore-controlled concurrency limit of 5. "
# "Extracts rank, title, score, comment count, author, and link for each story. "
# "Handles job posts with missing score and comment data gracefully using a two-path extraction strategy. "
# "Implements exponential backoff retry logic with up to 4 attempts per page, soft rate-limit detection via empty-page checking, and full structured logging to both terminal and log file with timestamped INFO, WARNING, ERROR, and CRITICAL levels. "
# "Delivers clean timestamped CSV output alongside a complete scraper log file."
