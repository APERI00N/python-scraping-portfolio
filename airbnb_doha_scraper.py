# ══════════════════════════════════════════════════════════════════════════════
#
#  AIRBNB DOHA LISTINGS SCRAPER
#  Target  : https://www.airbnb.com/s/doha/homes?currency=QAR
#  Output  : CSV file with one row per listing across all paginated pages
#
# ── HOW TO READ THIS SCRIPT ───────────────────────────────────────────────────
#
#  Read the functions in this exact sequence — each one feeds the next:
#
#  #1  fetch_page()            → fetch one page of HTML from Airbnb
#  #2  extract_raw_json()      → pull the JSON string out of the script tag
#  #3  parse_listings()        → navigate JSON path → return list of raw dicts
#  #4  extract_cursors()       → pull pagination cursors from the same JSON
#  #5  decode_listing_id()     → decode base64 listing ID → real numeric ID
#  #6  build_listing_url()     → build full Airbnb URL from numeric ID
#  #7  clean_price()           → convert raw price string → float
#  #8  parse_bed_bath()        → extract bedrooms / beds / baths from list
#  #9  build_parcel()          → assemble one clean dict from one raw listing
#  #10 export_to_csv()         → save list of parcels → CSV file
#  #11 main()                  → orchestrator — calls everything above in order
#
# ══════════════════════════════════════════════════════════════════════════════


# ── IMPORTS ───────────────────────────────────────────────────────────────────

import asyncio
import base64
import csv
import json
import logging
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Optional

import requests
from bs4 import BeautifulSoup


# ── LOGGING SETUP ─────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("airbnb_scraper_log.txt", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)


# ── CONFIG ────────────────────────────────────────────────────────────────────

BASE_URL = "https://www.airbnb.com/s/doha/homes"
CURRENCY_PARAM = "currency=QAR"
PATTERN = re.compile(r"[\d,]")
TARGET_URL = f"{BASE_URL}?{CURRENCY_PARAM}"
OUTPUT_CSV = f"airbnb_doha_{date.today()}.csv"
RETRY_LIMIT = 3
DELAY_BETWEEN = 2  # seconds to wait between page requests
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://www.google.com/",
}


# ── DATA MODEL ────────────────────────────────────────────────────────────────


@dataclass
class Listing:
    #
    # One Airbnb property listing.
    # Every field is Optional — if Airbnb does not return a value for that
    # field on a given listing, it stays None instead of crashing the script.
    #
    title: Optional[str] = field(default=None)
    subtitle: Optional[str] = field(default=None)
    rating: Optional[str] = field(default=None)
    total_price: Optional[float] = field(default=None)
    qualifier: Optional[str] = field(default=None)
    per_night: Optional[float] = field(default=None)
    bedrooms: Optional[str] = field(default=None)
    beds: Optional[str] = field(default=None)
    baths: Optional[str] = field(default=None)
    listing_id: Optional[str] = field(default=None)
    latitude: Optional[float] = field(default=None)
    longitude: Optional[float] = field(default=None)
    url: Optional[str] = field(default=None)


# ── UTILITY FUNCTIONS ─────────────────────────────────────────────────────────


def clean_price(raw: str | None) -> float | None:
    #
    # INPUT  : str  — raw price string as it comes from Airbnb JSON
    #          e.g. "ر.ق2,451"  or  "$177.21"  or  None
    #
    # OUTPUT : float — plain number with no currency symbol or commas
    #          e.g. 2451.0  or  177.21  or  None if input was None / unparseable
    #
    # SAMPLE INPUT  : "ر.ق2,451"
    # SAMPLE OUTPUT : 2451.0
    #
    try:
        if not raw:
            return None
        # strip everything except digits, dots, commas
        str_num = re.findall(PATTERN, raw)
        cleaned = "".join(str_num)
        # remove commas used as thousand separators
        cleaned = cleaned.replace(",", "")
        return float(cleaned)
    except (ValueError, TypeError) as e:
        logger.warning(f"clean_price() — could not parse '{raw}': {e}")
        return None


def decode_listing_id(encoded_id: str | None) -> str | None:
    #
    # INPUT  : str  — base64 encoded listing ID from demandStayListing.id
    #          e.g. "RGVtYW5kU3RheUxpc3Rpbmc6MTY4OTMwNDMyNzk3MzMyOTE3Mg=="
    #
    # OUTPUT : str  — numeric listing ID only
    #          e.g. "1689304327973329172"
    #
    # SAMPLE INPUT  : "RGVtYW5kU3RheUxpc3Rpbmc6MTY4OTMwNDMyNzk3MzMyOTE3Mg=="
    # SAMPLE OUTPUT : "1689304327973329172"
    #
    # HOW IT WORKS  : the base64 string decodes to "DemandStayListing:1689304..."
    #                 we split on ":" and take the second part
    #
    try:
        if not encoded_id:
            return None
        decoded = base64.b64decode(encoded_id).decode("utf-8")
        # decoded looks like: "DemandStayListing:1689304327973329172"
        return decoded.split(":")[-1]
    except Exception as e:
        logger.warning(f"decode_listing_id() — could not decode '{encoded_id}': {e}")
        return None


def build_listing_url(numeric_id: str | None) -> str | None:
    #
    # INPUT  : str  — numeric listing ID
    #          e.g. "1689304327973329172"
    #
    # OUTPUT : str  — full clickable Airbnb URL for that listing
    #          e.g. "https://www.airbnb.com/rooms/1689304327973329172"
    #
    # SAMPLE INPUT  : "1689304327973329172"
    # SAMPLE OUTPUT : "https://www.airbnb.com/rooms/1689304327973329172"
    #
    try:
        if not numeric_id:
            return None
        return f"https://www.airbnb.com/rooms/{numeric_id}"
    except Exception as e:
        logger.warning(f"build_listing_url() — error: {e}")
        return None


def parse_bed_bath(
    primary_line: list | None,
) -> tuple[str | None, str | None, str | None]:
    #
    # INPUT  : list — the primaryLine list from structuredContent
    #          each item is a dict with keys: "type" and "body"
    #          e.g. [
    #                  {"type": "BEDINFO",      "body": "2 bedrooms"},
    #                  {"type": "BEDINFO",      "body": "2 king beds"},
    #                  {"type": "BATHROOMINFO", "body": "1.5 baths"}
    #               ]
    #
    # OUTPUT : tuple of 3 strings → (bedrooms, beds, baths)
    #          e.g. ("2 bedrooms", "2 king beds", "1.5 baths")
    #          any of the three can be None if Airbnb did not include it
    #
    # SAMPLE INPUT  : [{"type": "BEDINFO", "body": "2 bedrooms"}, ...]
    # SAMPLE OUTPUT : ("2 bedrooms", "2 king beds", "1.5 baths")
    #
    bedrooms = None
    beds = None
    baths = None

    try:
        if not primary_line:
            return bedrooms, beds, baths

        for item in primary_line:
            body = item.get("body", "")
            kind = item.get("type", "")

            if kind == "BEDINFO" and "bedroom" in body:
                bedrooms = body
            elif kind == "BEDINFO" and "bed" in body:
                beds = body
            elif kind == "BATHROOMINFO":
                baths = body

    except Exception as e:
        logger.warning(f"parse_bed_bath() — unexpected error: {e}")

    return bedrooms, beds, baths


# ── CORE WORKER FUNCTIONS ─────────────────────────────────────────────────────


def fetch_page(url: str, retry: int = RETRY_LIMIT) -> str | None:  # #1
    #
    # INPUT  : str  — full URL to fetch
    #          e.g. "https://www.airbnb.com/s/doha/homes?currency=QAR&cursor=eyJ..."
    #          int  — number of retry attempts (default: RETRY_LIMIT)
    #
    # OUTPUT : str  — raw HTML of the page as a string
    #          e.g. "<!DOCTYPE html><html>.....</html>"
    #          returns None if all retries are exhausted or request fails
    #
    # SAMPLE INPUT  : "https://www.airbnb.com/s/doha/homes?currency=QAR"
    # SAMPLE OUTPUT : "<!DOCTYPE html><html lang='en'>..."  (800KB+ string)
    #
    for attempt in range(retry):
        try:
            response = requests.get(url, headers=HEADERS, timeout=15)
            response.raise_for_status()
            logger.info(
                f"fetch_page() — page fetched OK | status: {response.status_code} | url: {url}"
            )
            return response.text

        except requests.exceptions.Timeout:
            if (attempt + 1) == retry:
                logger.error(
                    f"fetch_page() — all {retry} attempts exhausted | url: {url}"
                )
                return None
            wait_time = 2 ** (attempt + 1)
            logger.warning(
                f"fetch_page() — timeout on attempt {attempt + 1}/{retry} — retrying in {wait_time}s"
            )
            time.sleep(wait_time)

        except requests.exceptions.RequestException as e:
            logger.error(f"fetch_page() — request error: {e}")
            return None

        except Exception as e:
            logger.exception(f"fetch_page() — unexpected error: {e}")
            return None


def extract_raw_json(html: str | None) -> dict | None:  # #2
    #
    # INPUT  : str  — raw HTML string of the full Airbnb page
    #          e.g. "<!DOCTYPE html><html>...<script id='data-deferred-state-0'>...</html>"
    #
    # OUTPUT : dict — the parsed JSON object extracted from the script tag
    #          e.g. {"niobeClientData": [...]}
    #          returns None if the script tag is missing (page was blocked)
    #
    # SAMPLE INPUT  : full HTML string (800KB+)
    # SAMPLE OUTPUT : {"niobeClientData": [[...]]}
    #
    try:
        if not html:
            logger.error("extract_raw_json() — received empty HTML")
            return None

        soup = BeautifulSoup(html, "html.parser")
        tag = soup.find("script", {"id": "data-deferred-state-0"})

        if tag is None:
            logger.error(
                "extract_raw_json() — script tag not found — page may be blocked"
            )
            return None

        return json.loads(tag.string)

    except json.JSONDecodeError as e:
        logger.error(f"extract_raw_json() — JSON parse error: {e}")
        return None
    except Exception as e:
        logger.exception(f"extract_raw_json() — unexpected error: {e}")
        return None


def parse_listings(data: dict | None) -> list | None:  # #3
    #
    # INPUT  : dict — the full parsed JSON object from extract_raw_json()
    #          e.g. {"niobeClientData": [[...]]}
    #
    # OUTPUT : list — list of raw listing dicts (18 items per page)
    #          e.g. [{"title": "Apartment in Doha", "subtitle": "...", ...}, ...]
    #          returns None if the path does not exist in the JSON
    #
    # SAMPLE INPUT  : {"niobeClientData": [[string, {"data": {"presentation": ...}}]]}
    # SAMPLE OUTPUT : [{"title": "Apartment in Doha", ...}, {"title": "..."}, ...]
    #
    try:
        if not data:
            return None

        listings = data["niobeClientData"][0][1]["data"]["presentation"]["staysSearch"][
            "results"
        ]["searchResults"]

        logger.info(f"parse_listings() — found {len(listings)} listings on this page")
        return listings

    except (KeyError, IndexError, TypeError) as e:
        logger.error(
            f"parse_listings() — navigation error — path may have changed: {e}"
        )
        return None
    except Exception as e:
        logger.exception(f"parse_listings() — unexpected error: {e}")
        return None


def extract_cursors(data: dict | None) -> list | None:  # #4
    #
    # INPUT  : dict — the full parsed JSON object from extract_raw_json()
    #          same object passed to parse_listings()
    #
    # OUTPUT : list — list of base64 cursor strings for all pages
    #          e.g. ["eyJzZWN0aW9uX...", "eyJzZWN0aW9uX...", ...]  (15 cursors)
    #          cursor[0]  = page 1  (items_offset: 0)
    #          cursor[1]  = page 2  (items_offset: 18)
    #          cursor[2]  = page 3  (items_offset: 36)  and so on
    #
    # SAMPLE INPUT  : {"niobeClientData": [...]}
    # SAMPLE OUTPUT : ["eyJzZWN0aW9uX29mZnNldCI6MCwia...", ...]
    #
    try:
        if not data:
            return None

        cursors = data["niobeClientData"][0][1]["data"]["presentation"]["staysSearch"][
            "results"
        ]["paginationInfo"]["pageCursors"]

        logger.info(f"extract_cursors() — found {len(cursors)} page cursors")
        return cursors

    except (KeyError, IndexError, TypeError) as e:
        logger.error(f"extract_cursors() — navigation error: {e}")
        return None
    except Exception as e:
        logger.exception(f"extract_cursors() — unexpected error: {e}")
        return None


def build_parcel(raw: dict | None) -> dict | None:  # #5
    #
    # INPUT  : dict — one raw listing dict from the searchResults list
    #          e.g. {"title": "Apartment in Doha", "structuredDisplayPrice": {...}, ...}
    #          this is the noisy 16-key object directly from Airbnb's JSON
    #
    # OUTPUT : dict — one clean parcel with only the fields we want
    #          e.g. {"title": "Apartment in Doha", "total_price": 2451.0, ...}
    #          uses the Listing dataclass — any missing field stays None
    #          returns None only if the listing has no title (unidentifiable)
    #
    # SAMPLE INPUT  : {"title": "Apartment in Doha", "avgRatingLocalized": "New", ...}
    # SAMPLE OUTPUT : {"title": "Apartment in Doha", "rating": "New", "total_price": 2451.0, ...}
    #
    try:
        if not raw:
            return None

        # ── flat fields ───────────────────────────────────────────────────────
        title = raw.get("title")
        subtitle = raw.get("subtitle")
        rating = raw.get("avgRatingLocalized")

        if not title:
            logger.warning("build_parcel() — listing has no title, skipping")
            return None

        # ── price block ───────────────────────────────────────────────────────
        price_block = raw.get("structuredDisplayPrice") or {}
        primary = price_block.get("primaryLine") or {}
        explanation = price_block.get("explanationData") or {}

        total_price_raw = primary.get("price")
        qualifier = primary.get("qualifier")

        # per night is buried 4 levels deep inside explanationData
        try:
            per_night_raw = explanation["priceDetails"][0]["items"][0]["description"]
        except (KeyError, IndexError, TypeError):
            per_night_raw = None

        total_price = clean_price(total_price_raw)
        per_night = clean_price(per_night_raw)

        # ── bed / bath ────────────────────────────────────────────────────────
        primary_line = (raw.get("structuredContent") or {}).get("primaryLine")
        bedrooms, beds, baths = parse_bed_bath(primary_line)

        # ── listing ID → URL ──────────────────────────────────────────────────
        demand = raw.get("demandStayListing") or {}
        encoded_id = demand.get("id")
        numeric_id = decode_listing_id(encoded_id)
        url = build_listing_url(numeric_id)

        # ── coordinates ───────────────────────────────────────────────────────
        try:
            coord = demand["location"]["coordinate"]
            latitude = coord.get("latitude")
            longitude = coord.get("longitude")
        except (KeyError, TypeError):
            latitude = None
            longitude = None

        # ── warn on missing fields ────────────────────────────────────────────
        parcel = asdict(
            Listing(
                title=title,
                subtitle=subtitle,
                rating=rating,
                total_price=total_price,
                qualifier=qualifier,
                per_night=per_night,
                bedrooms=bedrooms,
                beds=beds,
                baths=baths,
                listing_id=numeric_id,
                latitude=latitude,
                longitude=longitude,
                url=url,
            )
        )

        for key, value in parcel.items():
            if value is None:
                logger.warning(f"build_parcel() — [{title}] — missing field: {key}")

        return parcel

    except Exception as e:
        logger.exception(f"build_parcel() — unexpected error: {e}")
        return None


def export_to_csv(data: list, file_name: str = OUTPUT_CSV) -> None:  # #6
    #
    # INPUT  : list — list of parcel dicts produced by build_parcel()
    #          e.g. [{"title": "Apartment in Doha", "total_price": 2451.0, ...}, ...]
    #          str  — output file name (default: OUTPUT_CSV from config)
    #
    # OUTPUT : None — writes a UTF-8 CSV file to disk
    #          one header row + one row per listing
    #          file name is logged on success
    #
    # SAMPLE INPUT  : [{"title": "Apartment in Doha", ...}, {"title": "..."}, ...]
    # SAMPLE OUTPUT : file saved → "airbnb_doha_2026-05-22.csv"
    #
    try:
        if not isinstance(data, list):
            logger.error(f"export_to_csv() — expected list, got {type(data)}")
            return

        if not data:
            logger.warning("export_to_csv() — empty list, nothing saved")
            return

        with open(file_name, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=data[0].keys())
            writer.writeheader()
            writer.writerows(data)

        logger.info(
            f"export_to_csv() — CSV saved | {len(data)} rows | file: {file_name}"
        )

    except Exception as e:
        logger.exception(f"export_to_csv() — unexpected error: {e}")


# ── MAIN ──────────────────────────────────────────────────────────────────────


def main() -> None:  # #7
    #
    # Orchestrator — calls every function above in sequence.
    # Does not contain any parsing, navigation, or transformation logic.
    # All data is saved to CSV inside the finally block — even if the
    # scrape partially fails, whatever was collected is not lost.
    #
    all_parcels = []

    logger.info("=" * 70)
    logger.info("SCRAPER STARTED")
    logger.info(f"Target URL  : {TARGET_URL}")
    logger.info(f"Output CSV  : {OUTPUT_CSV}")
    logger.info("=" * 70)

    try:
        # ── STEP 1: fetch page 1 to get cursors ──────────────────────────────
        html = fetch_page(TARGET_URL)
        if not html:
            logger.error("main() — could not fetch page 1, aborting")
            return

        data = extract_raw_json(html)
        if not data:
            logger.error("main() — could not extract JSON from page 1, aborting")
            return

        # ── STEP 2: collect all page cursors from page 1 ─────────────────────
        cursors = extract_cursors(data)
        if not cursors:
            logger.error("main() — no cursors found, aborting")
            return

        logger.info(f"main() — {len(cursors)} pages to scrape")

        # ── STEP 3: loop through every cursor (= every page) ─────────────────
        for page_num, cursor in enumerate(cursors, start=1):
            logger.info(f"main() — scraping page {page_num}/{len(cursors)}")

            # build the paginated URL by appending cursor as a query param
            page_url = f"{TARGET_URL}&cursor={cursor}"
            page_html = fetch_page(page_url)

            if not page_html:
                logger.warning(f"main() — page {page_num} failed, skipping")
                continue

            page_data = extract_raw_json(page_html)
            if not page_data:
                logger.warning(f"main() — page {page_num} JSON missing, skipping")
                continue

            raw_listings = parse_listings(page_data)
            if not raw_listings:
                logger.warning(f"main() — page {page_num} has no listings, skipping")
                continue

            # ── STEP 4: build a clean parcel for each listing ─────────────────
            for raw in raw_listings:
                parcel = build_parcel(raw)
                if parcel:
                    all_parcels.append(parcel)

            # polite delay between requests
            if page_num < len(cursors):
                time.sleep(DELAY_BETWEEN)

    except Exception as e:
        logger.exception(f"main() — unexpected error: {e}")

    finally:
        # always save — even partial data is valuable
        export_to_csv(all_parcels)

        logger.info("-" * 70)
        logger.info("FINAL SUMMARY")
        logger.info(f"Pages scraped   : {len(cursors) if 'cursors' in dir() else 0}")
        logger.info(f"Rows collected  : {len(all_parcels)}")
        logger.info(f"Output file     : {OUTPUT_CSV}")
        logger.info("-" * 70)


# ── ENTRY POINT ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    main()
