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
            f"coinmarketcap_scraper_log_{date.today()}.txt", encoding="utf-8"
        ),
    ],
)
logger = logging.getLogger(__name__)

# ── CONFIG ─────────────────────────────────────────────────────────────────────
TARGET_URL = "https://coinmarketcap.com/"
OUTPUT_CSV = f"coinmarketcap_{date.today()}.csv"
CACHE_JSON = "coinmarketcap_raw.json"
RETRY_LIMIT = 3
QUOTE_INDEX = 2  # USD quote slot inside coin["quotes"]


# ── CSV EXPORT ─────────────────────────────────────────────────────────────────
def export_to_csv(data: list, file_name: str = "unknown.csv") -> None:
    try:
        if not isinstance(data, list):
            logger.error(f"export_to_csv() expected a list but received {type(data)}")
            return

        if not data:
            logger.warning("export_to_csv called with empty list — nothing saved")
            return

        with open(file_name, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=data[0].keys())
            writer.writeheader()
            writer.writerows(data)

        logger.info(f"CSV saved — {len(data)} rows — file: {file_name}")

    except Exception as e:
        logger.exception(f"export_to_csv() threw an unexpected error:\n{e}")


# ── EXPORT JSON DATA  ─────────────────────────────────────────────────────────────────
def save_json(data: dict, file: str = CACHE_JSON) -> None:
    try:
        with open(file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        logger.info(f"Raw JSON cached — file: {file}")
    except Exception as e:
        logger.exception(f"save_json() threw an unexpected error:\n{e}")


# ── IMPORT JSON DATA ─────────────────────────────────────────────────────────────────
def load_json(file: str = CACHE_JSON) -> dict | None:
    try:
        with open(file, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        logger.error(f"load_json() — file not found: {file}")
        return None
    except json.JSONDecodeError as e:
        logger.error(f"load_json() — invalid JSON in {file}:\n{e}")
        return None


# ── DATA MODEL ─────────────────────────────────────────────────────────────────
@dataclass
class Coin:
    # FIX 1: Corrected type hints — symbol is str, financial fields are float
    name: Optional[str] = field(default=None)
    symbol: Optional[str] = field(default=None)
    price_usd: Optional[float] = field(default=None)
    change_in_percent_24h: Optional[float] = field(default=None)
    market_cap: Optional[float] = field(default=None)
    volume_24h: Optional[float] = field(default=None)


# ── FIELD EXTRACTOR ────────────────────────────────────────────────────────────
def coin_row_builder(coin: dict) -> dict | None:
    try:
        is_ok = True
        quote = coin.get("quotes", [{}] * (QUOTE_INDEX + 1))[QUOTE_INDEX]
        # FIX 2: Corrected typo "unkuown" → "unknown"
        name = coin.get("name", "unknown")
        symbol = coin.get("symbol")
        price_usd = quote.get("price")
        change_in_percent_24h = quote.get("percentChange24h")
        market_cap = quote.get("marketCapByTotalSupply")
        volume_24h = quote.get("volume24h")

        coin_dict = asdict(
            Coin(name, symbol, price_usd, change_in_percent_24h, market_cap, volume_24h)
        )

        for key, value in coin_dict.items():
            if value is None:
                logger.warning(f"{name} | {key} : missing |")
                is_ok = False

        if is_ok:
            logger.info(f"{name} successfully extracted")

        return coin_dict

    except (IndexError, KeyError, TypeError) as e:
        logger.error(f"coin_row_builder failed on coin | {coin} | reason ====> {e}")
        return None


# ── NEXT_DATA FETCHER ──────────────────────────────────────────────────────────
async def fetch_next_data(browser, retry: int = RETRY_LIMIT) -> dict | None:
    """
    Launches a fresh browser context, navigates to CoinMarketCap,
    and extracts the embedded __NEXT_DATA__ JSON payload.
    Retries with exponential back-off on timeout.
    """
    context = None
    for attempt in range(retry):
        try:
            context = await browser.new_context()
            page = await context.new_page()
            logger.info(f"Attempt {attempt + 1}/{retry} — navigating to {TARGET_URL}")
            await page.goto(TARGET_URL, wait_until="networkidle")

            raw = await page.evaluate(
                "() => document.getElementById('__NEXT_DATA__').textContent"
            )

            if not raw:
                logger.error("__NEXT_DATA__ element found but returned empty content")
                return None

            logger.info("__NEXT_DATA__ extracted successfully")
            return json.loads(raw)

        except PlaywrightTimeoutError:
            if (attempt + 1) == retry:
                logger.error(
                    f"All {retry} attempts exhausted — cannot load {TARGET_URL}"
                )
                return None

            wait_time = 2 ** (attempt + 1)
            logger.warning(
                f"Timeout on attempt {attempt + 1}/{retry} — retrying in {wait_time}s"
            )
            await asyncio.sleep(wait_time)

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse __NEXT_DATA__ as JSON:\n{e}")
            return None

        except Exception as e:
            logger.exception(f"fetch_next_data() threw an unexpected error:\n{e}")
            return None

        finally:
            if context:
                await context.close()
                context = None

    return None


# ── KEY-PATH RESOLVER ──────────────────────────────────────────────────────────
def resolve_coin_list(raw: dict) -> list | None:
    """
    Navigates the deeply nested __NEXT_DATA__ structure to reach
    the cryptoCurrencyList. Returns None and logs clearly if any
    key is missing so failures are easy to diagnose.
    """
    try:
        coin_list = raw["props"]["dehydratedState"]["queries"][2]["state"]["data"][
            "data"
        ]["listing"]["cryptoCurrencyList"]

        logger.info(f"Coin list resolved — {len(coin_list)} coins found")
        return coin_list

    except (KeyError, IndexError, TypeError) as e:
        logger.error(
            f"resolve_coin_list() — unexpected data structure, key path broke:\n{e}"
        )
        return None


# ── COIN PARSER ────────────────────────────────────────────────────────────────
def parse_coins(coin_list: list) -> list[dict]:
    """
    Iterates the raw coin list and builds clean dicts using
    the named field extractor.
    """
    parsed = []
    # FIX 6: Track and log how many coins were skipped due to extraction errors
    failed = 0

    for coin in coin_list:
        coin_row = coin_row_builder(coin)
        if coin_row:
            parsed.append(coin_row)
        else:
            failed += 1

    if failed:
        logger.warning(
            f"parse_coins() — {failed} coins skipped due to extraction errors"
        )

    return parsed


# ── MAIN ───────────────────────────────────────────────────────────────────────
async def main() -> None:
    raw_data = None
    coin_data = []
    browser = None

    logger.info("=" * 70)
    logger.info("COINMARKETCAP SCRAPER STARTED")
    logger.info(f"Target URL : {TARGET_URL}")
    logger.info(f"Output CSV : {OUTPUT_CSV}")
    logger.info("=" * 70)

    try:
        async with Stealth().use_async(async_playwright()) as p:
            browser = await p.chromium.launch()
            # ── FETCH ──────────────────────────────────────────────────────────
            raw_data = await fetch_next_data(browser)

            if raw_data is None:
                logger.critical("Failed to fetch page data — aborting")
                return

            # ── CACHE ──────────────────────────────────────────────────────────
            save_json(raw_data, CACHE_JSON)

            # ── PARSE ──────────────────────────────────────────────────────────
            coin_list = resolve_coin_list(raw_data)

            if coin_list is None:
                logger.critical("Could not resolve coin list from raw data — aborting")
                return

            coin_data = parse_coins(coin_list)

    except Exception as e:
        logger.critical(f"Unrecoverable error in main():\n{e}")

    finally:
        if browser:
            await browser.close()
            logger.info("Browser closed")

        # ── EXPORT ────────────────────────────────────────────────────────────
        export_to_csv(coin_data, OUTPUT_CSV)

        # ── SUMMARY ───────────────────────────────────────────────────────────
        logger.info("-" * 70)
        logger.info("FINAL SUMMARY")
        logger.info(f"Coins collected   : {len(coin_data)}")
        logger.info(f"Raw JSON cache    : {CACHE_JSON}")
        logger.info(f"Output CSV        : {OUTPUT_CSV}")
        logger.info("-" * 70)


asyncio.run(main())
