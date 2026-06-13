from curl_cffi import requests
from bs4 import BeautifulSoup
import re
import json


def fetch_page(url):
    response = requests.get(url, impersonate="chrome120")
    soup = BeautifulSoup(response.text, "html.parser")
    inline_scripts = [
        script.string for script in soup.find_all("script", src=False) if script.string
    ]
    return max(inline_scripts, key=len)


def unescape_next_payload(raw_script):
    # Strip the Next.js flight wrapper
    inner = re.sub(r"^self\.__next_f\.push\(\[1,\"", "", str(raw_script).strip())
    inner = re.sub(r"\"\]\)$", "", inner)
    # Unescape the JSON string encoding
    return inner.encode("raw_unicode_escape").decode("unicode_escape")


def extract_products(unescaped):
    start = unescaped.find('"products":[') + len('"products":')
    if start < len('"products":'):
        raise ValueError("No 'products' key found in payload")

    # Walk brackets to find the matching closing ]
    depth = 0
    end = start
    for i, ch in enumerate(unescaped[start:], start):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break

    return json.loads(unescaped[start:end])


def parse_product(p):
    attrs = p.get("attributes", {})
    images = p.get("productimage_set", [])

    return {
        "pk": p.get("pk"),
        "name": p.get("name"),
        "sku": p.get("sku"),
        "brand": attrs.get("brand"),
        "price": p.get("price"),
        "retail_price": p.get("retail_price"),
        "currency": p.get("currency_type"),
        "discount_amount": p.get("discount_amount"),
        "discount_ratio": p.get("discount_ratio"),
        "in_stock": p.get("in_stock"),
        "unit_type": p.get("unit_type"),
        "url": "https://gcc.luluhypermarket.com" + p.get("absolute_url", ""),
        "image": images[0]["image"] if images else None,
    }


def scrape(url):
    raw_script = fetch_page(url)
    unescaped = unescape_next_payload(raw_script)
    raw_products = extract_products(unescaped)
    return [parse_product(p) for p in raw_products]


if __name__ == "__main__":
    url = "https://gcc.luluhypermarket.com/en-qa/electronics-tv/"
    products = scrape(url)

    print(f"Scraped {len(products)} products\n")
    for p in products[:3]:
        print(json.dumps(p, indent=2, ensure_ascii=False))
        print()

    # Save to JSON
    with open("lulu_products.json", "w", encoding="utf-8") as f:
        json.dump(products, f, indent=2, ensure_ascii=False)
    print("Saved to lulu_products.json")
