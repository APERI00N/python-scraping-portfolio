import asyncio
import csv
import json
import logging
import random
from datetime import date
from typing import Optional
from dataclasses import dataclass, field, asdict
from playwright.async_api import (
    async_playwright,
    TimeoutError as PlaywrightTimeoutError,
)
from playwright_stealth import Stealth


# ── LOGGING SETUP ──────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            f"imdb_top_movies_log_{date.today()}.txt", encoding="utf-8"
        ),
    ],
)
logger = logging.getLogger(__name__)

# ── CONFIG ─────────────────────────────────────────────────────────────────────
TARGET_URL = "https://www.imdb.com/chart/top/"
FILE_CSV = f"imdb_top_movies_{date.today()}.csv"
FILE_JSON = f"imdb_top_movies_{date.today()}.json"
RETRY_LIMIT = 3


# ── CSV EXPORT ─────────────────────────────────────────────────────────────────
def export_to_csv(data: list, file_name: str = FILE_CSV) -> None:
    try:
        if not isinstance(data, list):
            logger.error("export_to_csv() — expected list, got %s", type(data))
            return

        if not data:
            logger.warning("export_to_csv() — empty list, nothing saved")
            return

        with open(file_name, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=data[0].keys())
            writer.writeheader()
            writer.writerows(data)

        logger.info("export_to_csv() — saved %d rows to %s", len(data), file_name)

    except Exception as e:
        logger.exception("export_to_csv() — unexpected error: %s", e)


# ── SAVE JSON ──────────────────────────────────────────────────────────────────
def save_json(data: dict, file: str = FILE_JSON) -> None:
    try:
        with open(file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        logger.info("save_json() — raw data cached to %s", file)
    except Exception as e:
        logger.exception("save_json() — unexpected error: %s", e)


# ── LOAD JSON ──────────────────────────────────────────────────────────────────
def load_json(file: str = FILE_JSON) -> dict | None:
    try:
        with open(file, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        logger.error("load_json() — file not found: %s", file)
        return None
    except json.JSONDecodeError as e:
        logger.error("load_json() — invalid JSON in %s: %s", file, e)
        return None


# ── MOVIE DATACLASS ────────────────────────────────────────────────────────────
@dataclass
class Movie:
    rank: Optional[int] = field(default=0)
    imdb_id: Optional[str] = field(default=None)
    title: Optional[str] = field(default=None)
    release_year: Optional[int] = field(default=0)
    rating: Optional[float] = field(default=0.0)
    vote_count: Optional[int] = field(default=0)
    runtime_sec: Optional[int] = field(default=0)
    runtime_min: Optional[int] = field(default=0)
    genres: Optional[str] = field(default=None)
    plot: Optional[str] = field(default=None)


# ── MOVIE ROW BUILDER ──────────────────────────────────────────────────────────
def movie_row_builder(raw_movie: dict) -> dict | None:

    node = raw_movie.get("node", {})

    if not node:
        logger.warning(
            "movie_row_builder() — 'node' key missing or empty, skipping entry"
        )
        return None

    rank = raw_movie.get("currentRank")
    imdb_id = node.get("id")
    title = node.get("titleText", {}).get("text")
    release_year = node.get("releaseYear", {}).get("year", 0)
    rating = node.get("ratingsSummary", {}).get("aggregateRating", 0.0)
    vote_count = node.get("ratingsSummary", {}).get("voteCount", 0)
    runtime_sec = node.get("runtime", {}).get("seconds", 0)
    runtime_min = round(runtime_sec / 60)
    genres_raw = [
        g.get("genre", {}).get("text", "")
        for g in node.get("titleGenres", {}).get("genres", [])
    ]
    genres = ", ".join(genres_raw) if genres_raw else ""
    plot = node.get("plot", {}).get("plotText", {}).get("plainText")

    movie_data = Movie(
        rank=rank,
        imdb_id=imdb_id,
        title=title,
        release_year=release_year,
        rating=rating,
        vote_count=vote_count,
        runtime_sec=runtime_sec,
        runtime_min=runtime_min,
        genres=genres,
        plot=plot,
    )

    movie_dict = asdict(movie_data)

    # Log any fields that came back empty (for visibility, not skipping)
    missing = [key for key, value in movie_dict.items() if not value]
    if missing:
        logger.warning(
            "movie_row_builder() — empty fields for '%s' (id=%s): %s",
            title,
            imdb_id,
            missing,
        )

    return movie_dict


# ── MOVIE PARSER ───────────────────────────────────────────────────────────────
def parse_movies(raw_movies_list: list) -> list[dict]:
    """Iterates the raw movies list and builds clean dicts via movie_row_builder."""
    parsed = []
    failed = 0

    for raw_movie in raw_movies_list:
        movie_row = movie_row_builder(raw_movie)
        if movie_row:
            parsed.append(movie_row)
        else:
            failed += 1

    if failed:
        logger.warning(
            "parse_movies() — %d movies skipped due to extraction errors", failed
        )

    logger.info("parse_movies() — %d movies parsed successfully", len(parsed))
    return parsed


# ── KEY-PATH RESOLVER ──────────────────────────────────────────────────────────
def resolve_movies_list(raw: dict) -> list | None:
    """
    Navigates the deeply nested __NEXT_DATA__ structure to reach
    the list of movies. Returns None and logs clearly if any
    key is missing so failures are easy to diagnose.
    """
    try:
        movies_list = (
            raw.get("props", {})
            .get("pageProps", {})
            .get("pageData", {})
            .get("chartTitles", {})
            .get("edges", [])
        )

        if not movies_list:
            logger.error("resolve_movies_list() — empty result, key path may be wrong")
            return None

        logger.info("resolve_movies_list() — %d movies found", len(movies_list))
        return movies_list

    except (KeyError, IndexError, TypeError) as e:
        logger.error("resolve_movies_list() — key path broke: %s", e)
        return None


# ── NEXT_DATA FETCHER ──────────────────────────────────────────────────────────
async def fetch_next_data(browser, retry: int = RETRY_LIMIT) -> dict | None:
    """
    Opens a fresh browser context, navigates to IMDB top chart,
    and extracts the embedded __NEXT_DATA__ JSON payload.
    Retries up to RETRY_LIMIT times with exponential back-off on timeout.
    """
    context = None

    for attempt in range(retry):
        try:
            context = await browser.new_context()
            page = await context.new_page()

            logger.info(
                "fetch_next_data() — attempt %d/%d | url=%s",
                attempt + 1,
                retry,
                TARGET_URL,
            )

            await page.goto(TARGET_URL, wait_until="networkidle")
            await page.wait_for_selector("#__NEXT_DATA__", state="attached")

            raw = await page.evaluate(
                "() => document.getElementById('__NEXT_DATA__').textContent"
            )

            if not raw:
                logger.error("fetch_next_data() — __NEXT_DATA__ element is empty")
                return None

            logger.info("fetch_next_data() — __NEXT_DATA__ extracted successfully")
            return json.loads(raw)

        except PlaywrightTimeoutError:
            if (attempt + 1) == retry:
                logger.error("fetch_next_data() — all %d attempts exhausted", retry)
                return None

            wait_secs = round(random.uniform(1, 5) + (2 ** (attempt + 1)), 2)
            logger.warning(
                "fetch_next_data() — timeout on attempt %d/%d, retrying in %.2fs",
                attempt + 1,
                retry,
                wait_secs,
            )
            await asyncio.sleep(wait_secs)

        except json.JSONDecodeError as e:
            logger.error(
                "fetch_next_data() — failed to parse __NEXT_DATA__ as JSON: %s", e
            )
            return None

        except Exception as e:
            logger.exception("fetch_next_data() — unexpected error: %s", e)
            return None

        finally:
            if context:
                await context.close()
                context = None

    return None


# ── MAIN ───────────────────────────────────────────────────────────────────────
async def main():
    raw_data = None
    clean_movies = []
    browser = None

    try:
        async with Stealth().use_async(async_playwright()) as p:
            browser = await p.chromium.launch()
            raw_data = await fetch_next_data(browser)

        if raw_data is None:
            logger.critical("main() — fetch failed, aborting")
            return

        save_json(raw_data)
        raw_movies_list = resolve_movies_list(raw_data)

        if not raw_movies_list:
            return
        clean_movies = parse_movies(raw_movies_list)
        logger.info("main() — scrape complete | movies_saved=%d", len(clean_movies))

    except Exception:
        logger.exception("main() — unrecoverable error")

    finally:
        if browser:
            await browser.close()
        export_to_csv(clean_movies)
        logger.info("-" * 70)
        logger.info("FINAL SUMMARY")
        logger.info("Movies collected : %d", len(clean_movies))
        logger.info("Raw JSON cache   : %s", FILE_JSON)
        logger.info("Output CSV       : %s", FILE_CSV)
        logger.info("-" * 70)


asyncio.run(main())
