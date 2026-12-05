"""
List.am cars scraper — every car from https://www.list.am/category/687 (Cars), with full details.

Only these four sections of the Cars page are scraped (nothing else on List.am),
each labelled in a `category` column:
    used       (1472) Վազքով մեքենաներ                      Cars with Mileage   (Passenger Cars > ...)
    new        (1473) Նոր մեքենաներ                          New Cars            (Passenger Cars > ...)
    salvage    (188)  Վթարված մեքենաներ որպես պահեստամաս    Salvage Cars for Parts
    auction    (124)  Ավտոմեքենաներ աճուրդներից             Cars from Auctions

Used + New together make up the whole Passenger Cars section (23).

One script per section (same options as this file, minus --category; each writes to its own
folder):  scrape_used_cars.py -> data/used,  scrape_new_cars.py -> data/new,
          scrape_salvage_cars.py -> data/salvage,  scrape_auction_cars.py -> data/auction

List.am only serves 250 pages (~25,000 ads) per search, but the Cars category has
far more than that. So the scraper:

  1. Splits the category into year ranges (and, if one year is still too big, price
     ranges) until each slice has fewer ads than the 250-page cap, using the ad count
     List.am shows on the page.
  2. Walks every page of every slice and collects the listing cards  -> index_<category>.jsonl
  3. Opens every car's page (several workers in parallel) and parses all details
     -> cars.jsonl (appended as it goes, so you can stop with Ctrl+C and resume)
  4. Exports cars.csv / cars.json (all categories) and, when several categories are in one
     folder, cars_used.csv, cars_new.csv, cars_salvage.csv, cars_auction.csv (+ .json).

Usage:
    pip install -r requirements.txt
    python listam_cars.py                              # all 4 sections into data/ (long: ~78k cars)
    python listam_cars.py --category salvage           # only "Salvage Cars for Parts"
    python listam_cars.py --category auction --category salvage
    python listam_cars.py --workers 4                  # more parallel item downloads
    python listam_cars.py --no-details                 # only listing cards (fast, ~800 requests)
    python listam_cars.py --limit 20 --out-dir test    # quick test
    python listam_cars.py --brand 85                   # only Tesla (bid=85)
    python listam_cars.py --year-from 2018 --price-to 20000
    python listam_cars.py --item 995103970 --item 23779771 --out-dir one
    python listam_cars.py --export-only                # rebuild CSV/JSON from cars.jsonl
    python listam_cars.py --refresh-index              # re-crawl the listing pages

Every ad's item page is checked against its breadcrumb; ads that turn out to belong to any
other category (promoted ads, --item IDs from elsewhere) are left out of the exports.

Re-running the same command resumes: cars already in cars.jsonl are skipped and the
saved index_<category>.jsonl files are reused (unless --refresh-index).

Respect List.am's terms of use and keep the request rate modest.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, fields
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from bs4 import BeautifulSoup

try:
    from curl_cffi import requests

    IMPERSONATE = True
except ImportError:  # pragma: no cover
    import requests

    IMPERSONATE = False
    print("[warn] curl_cffi not installed — using requests (List.am will likely return 403). "
          "Run: pip install curl_cffi", file=sys.stderr)

BASE_URL = "https://www.list.am"
# Sub-categories of https://www.list.am/category/687 (Ավտոմեքենաներ / Cars).
# key -> (category id, English name, Armenian name)
# used/new are the two halves of Passenger Cars (23); an ad's breadcrumb lists 23 *and* 1472/1473.
CATEGORIES = {
    "used": (1472, "Cars with Mileage", "Վազքով մեքենաներ"),
    "new": (1473, "New Cars", "Նոր մեքենաներ"),
    "salvage": (188, "Salvage Cars for Parts", "Վթարված մեքենաներ որպես պահեստամաս"),
    "auction": (124, "Cars from Auctions", "Ավտոմեքենաներ աճուրդներից"),
}
HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
if not IMPERSONATE:
    HEADERS["User-Agent"] = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                             "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

MAX_PAGES = 250                # List.am redirects page 251+ back to page 1
SLICE_CAP = 23_000             # max ads per slice (250 pages x ~100 ads, with margin)
MIN_YEAR, MAX_YEAR = 1900, date.today().year + 1
MAX_PRICE_USD = 50_000_000

ITEM_HREF_RE = re.compile(r"/item/(\d+)")
CATEGORY_HREF_RE = re.compile(r"/category/(\d+)(?:[/?]|$)")
AD_COUNT_RE = re.compile(r"([\d,]+)\s*Ads\b")
MILEAGE_RE = re.compile(r"(\d[\d,\s]*)\s*(km|miles?)", re.IGNORECASE)
IMG_RE = re.compile(r"img\.list\.am/f/(\d+)/(\d+)\.(?:webp|jpg|jpeg|png)")
CURRENCY = {"$": "USD", "֏": "AMD", "€": "EUR", "₽": "RUB"}
MILES_TO_KM = 1.609344
YES_NO = {"Yes", "No"}


@dataclass
class Car:
    item_id: str
    url: str
    category: str = ""           # "used" / "new" / "salvage" / "auction"
    category_name: str = ""      # "Passenger Cars" / ...
    # from the listing card
    title: str = ""
    price: str = ""
    price_value: int | None = None
    currency: str = ""
    card_details: str = ""
    district: str = ""
    tag: str = ""
    dealer: bool = False
    # from the item page
    location: str = ""
    seller: str = ""
    posted: str = ""
    renewed: str = ""
    year: int | None = None
    mileage: str = ""
    mileage_km: int | None = None
    price_vs_similar: str = ""
    avg_similar_price: str = ""
    price_history: list = field(default_factory=list)
    description: str = ""
    features: list = field(default_factory=list)
    photos: list = field(default_factory=list)
    breadcrumb: str = ""
    details: dict = field(default_factory=dict)  # {"Body Type": "Sedan", "Engine Size": "1.4 L", ...}
    scraped: bool = False                        # True once the item page was parsed

    @classmethod
    def from_dict(cls, d: dict) -> "Car":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


# ---------- helpers ----------
def _text(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)) if node else ""


def _to_int(s: str) -> int | None:
    digits = re.sub(r"\D", "", s or "")
    return int(digits) if digits else None


def parse_price(price: str) -> tuple[int | None, str]:
    if not price:
        return None, ""
    currency = next((code for sym, code in CURRENCY.items() if sym in price), "")
    return _to_int(price), currency


def parse_mileage(text: str) -> tuple[str, int | None]:
    m = MILEAGE_RE.search(text or "")
    if not m:
        return "", None
    value = _to_int(m.group(1))
    km = round(value * MILES_TO_KM) if value is not None and m.group(2).lower().startswith("mile") else value
    return m.group(0).strip(), km


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------- scraper ----------
class ListAmCars:
    def __init__(self, delay: tuple[float, float] = (1.0, 2.5)):
        self.delay = delay
        self.category = "used"  # set with use_category()
        self.category_id = CATEGORIES["used"][0]

    def use_category(self, key: str) -> None:
        self.category = key
        self.category_id = CATEGORIES[key][0]
        self._local = threading.local()

    @property
    def session(self):
        # curl_cffi sessions are not thread-safe: one per thread.
        if not hasattr(self._local, "session"):
            s = requests.Session(impersonate="chrome") if IMPERSONATE else requests.Session()
            s.headers.update(HEADERS)
            self._local.session = s
        return self._local.session

    def sleep(self) -> None:
        time.sleep(random.uniform(*self.delay))

    def get(self, url: str):
        """Return (soup, final_url) or (None, None)."""
        # Backoff 10, 20, 40, 80, 120, 120, 120 s (~8 min total) to ride out
        # rate limiting (403/429/503) and short network drops.
        attempts = 8
        for attempt in range(attempts):
            try:
                resp = self.session.get(url, timeout=30)
                if resp.status_code == 200:
                    return BeautifulSoup(resp.text, "lxml"), str(resp.url)
                if resp.status_code in (404, 410):
                    return None, None
                problem = f"HTTP {resp.status_code}"
            except Exception as exc:
                problem = str(exc).split(". See")[0]
            if attempt == attempts - 1:
                break
            wait = min(10 * 2 ** attempt, 120)
            log(f"  [retry {attempt + 1}] {url}: {problem} — waiting {wait}s")
            time.sleep(wait)
        log(f"  [gave up] {url}")
        return None, None

    # ----- category / slices -----
    def category_url(self, page: int, filters: dict) -> str:
        path = f"/en/category/{self.category_id}" + (f"/{page}" if page > 1 else "")
        return BASE_URL + path + ("?" + urlencode(filters) if filters else "")

    @staticmethod
    def ad_count(soup: BeautifulSoup) -> int | None:
        # The count only appears in <meta name="description" content="77,785 Ads. ...">
        meta = soup.find("meta", attrs={"name": "description"})
        m = AD_COUNT_RE.search(meta.get("content", "") if meta else "")
        if not m:
            m = AD_COUNT_RE.search(str(soup))
        if m:
            return int(m.group(1).replace(",", ""))
        # No count shown (e.g. zero results): fall back to whether any ad cards exist.
        return 0 if not soup.select('a[href*="/item/"]') else None

    def count(self, filters: dict) -> tuple[int, BeautifulSoup | None]:
        soup, _ = self.get(self.category_url(1, filters))
        self.sleep()
        if soup is None:
            # Never treat a failed request as "0 ads": that would silently drop a whole slice.
            raise RuntimeError(f"Could not load {self.category_url(1, filters)} — check your connection and retry")
        n = self.ad_count(soup)
        if n is None:  # cards but no count: assume it's too big so it gets split
            n = SLICE_CAP + 1
        return n, soup

    def plan_slices(self, base: dict) -> list[dict]:
        """Split the search into slices that each fit under the 250-page cap."""
        y_lo = int(base.pop("_a2_1", MIN_YEAR))
        y_hi = int(base.pop("_a2_2", MAX_YEAR))
        p_lo = int(base.pop("price1", 0))
        p_hi = int(base.pop("price2", MAX_PRICE_USD))
        priced = "crc" in base
        base.pop("crc", None)

        total, _ = self.count(dict(base))
        log(f"Total ads (any year/price): {total:,}")

        no_range = (y_lo, y_hi, p_lo, p_hi, priced) == (MIN_YEAR, MAX_YEAR, 0, MAX_PRICE_USD, False)
        if no_range and total <= SLICE_CAP:
            # Small enough to crawl in one go: no year filter, so cars without a year are kept too.
            log("Fits in one search — no splitting needed.")
            return [dict(base)] if total else []

        slices: list[dict] = []

        def with_price(f: dict, lo: int, hi: int) -> dict:
            return {**f, "price1": lo, "price2": hi, "crc": 1}

        def split_price(f: dict, lo: int, hi: int) -> None:
            q = with_price(f, lo, hi)
            n, _ = self.count(q)
            if n == 0:
                return
            if n <= SLICE_CAP or lo >= hi:
                if n > SLICE_CAP:
                    log(f"  [warn] {q} still has {n:,} ads; only the first {MAX_PAGES} pages are reachable")
                slices.append(q)
                log(f"  slice {q}: {n:,} ads")
                return
            mid = (lo + hi) // 2
            split_price(f, lo, mid)
            split_price(f, mid + 1, hi)

        def split_year(lo: int, hi: int) -> None:
            q = {**base, "_a2_1": lo, "_a2_2": hi}
            if priced:
                q = with_price(q, p_lo, p_hi)
            n, _ = self.count(q)
            if n == 0:
                return
            if n <= SLICE_CAP:
                slices.append(q)
                log(f"  slice years {lo}-{hi}: {n:,} ads")
            elif lo < hi:
                mid = (lo + hi) // 2
                split_year(lo, mid)
                split_year(mid + 1, hi)
            else:
                log(f"  year {lo} has {n:,} ads — splitting by price (cars without a price in this year will be missed)")
                split_price({**base, "_a2_1": lo, "_a2_2": hi}, p_lo, p_hi)

        split_year(y_lo, y_hi)
        log(f"Planned {len(slices)} slices.")
        return slices

    def parse_category(self, soup: BeautifulSoup) -> list[Car]:
        cars: dict[str, Car] = {}
        for a in soup.select('a[href*="/item/"]'):
            m = ITEM_HREF_RE.search(a.get("href", ""))
            if not m or m.group(1) in cars:
                continue
            item_id = m.group(1)
            price = _text(a.select_one(":scope > div.p"))
            price_value, currency = parse_price(price)
            cars[item_id] = Car(
                item_id=item_id,
                url=f"{BASE_URL}/en/item/{item_id}",
                category=self.category,
                category_name=CATEGORIES[self.category][1],
                title=_text(a.select_one(":scope > div.l")) or a.get("aria-label", ""),
                price=price,
                price_value=price_value,
                currency=currency,
                card_details=_text(a.select_one(":scope > div.at")),
                district=_text(a.select_one(".category-data-list-card__location")),
                tag=_text(a.select_one(':scope > div[class^="po"]:not(.po110)')),
                dealer=a.select_one(":scope > div.po110") is not None,
            )
        return list(cars.values())

    def crawl_slice(self, filters: dict, seen: set[str], on_cars) -> None:
        failures = 0
        for page in range(1, MAX_PAGES + 1):
            url = self.category_url(page, filters)
            soup, final_url = self.get(url)
            self.sleep()
            if soup is None:
                failures += 1
                log(f"    page {page}: FAILED — skipping it (use --refresh-index later to re-crawl)")
                if failures >= 3:
                    log("    3 failed pages in a row — moving to next slice")
                    return
                continue
            failures = 0
            if page > 1 and not re.search(rf"/category/{self.category_id}/{page}(?:\?|$)", final_url or ""):
                return  # redirected back to page 1: past the last page
            new = [c for c in self.parse_category(soup) if c.item_id not in seen]
            for c in new:
                seen.add(c.item_id)
            stop = on_cars(new)
            log(f"    page {page}: +{len(new)} (total {len(seen):,})")
            if stop:
                return
            has_next = any(_text(a).startswith("Next") for a in soup.select("a[href]"))
            if not has_next:
                return

    # ----- item page -----
    def parse_item(self, soup: BeautifulSoup, car: Car) -> None:
        if h1 := soup.find("h1"):
            car.title = _text(h1)

        price_el = soup.select_one(".xprice > span") or soup.select_one(".xprice")
        if price_el:
            car.price = _text(price_el)
            car.price_value, car.currency = parse_price(car.price)

        car.location = _text(soup.select_one("div.loc"))
        car.seller = _text(soup.select_one("span.nmsp"))
        car.dealer = car.dealer or bool(soup.select_one("div.po110"))
        car.breadcrumb = " > ".join(
            _text(e) for e in soup.select('[itemprop="itemListElement"] [itemprop="name"]')
        )
        # The breadcrumb links to the ad's real category (/category/16 > /category/687 > /category/124 ...).
        # Use it to set the category, and to blank it for ads outside the three allowed ones.
        crumb_ids = {int(m.group(1)) for a in soup.select('[itemprop="itemListElement"] a[href]')
                     if (m := CATEGORY_HREF_RE.search(a["href"]))}
        if crumb_ids:
            car.category, car.category_name = "", ""
            for key, (cat_id, name, _) in CATEGORIES.items():
                if cat_id in crumb_ids:
                    car.category, car.category_name = key, name

        for heading in soup.select("div.gt"):
            title = _text(heading)
            body = heading.find_next_sibling()
            if body is None:
                continue
            if title == "Description":
                car.description = body.get_text("\n", strip=True)
            elif title == "Price vs. Similar Ads":
                lines = [t for t in body.get_text("\n", strip=True).split("\n") if t]
                car.price_vs_similar = lines[0] if lines else ""
                car.avg_similar_price = next(
                    (l.replace("Avg.", "").strip() for l in lines if l.startswith("Avg.")), "")
            elif title == "Price History":
                car.price_history = []
                for row in body.select("tr"):
                    cells = [_text(td) for td in row.find_all(["td", "th"])]
                    if any(cells):
                        car.price_history.append(" | ".join(c for c in cells if c))

        car.details, car.features = {}, []
        for w in soup.select(".attr-info-wraper"):
            ps = [p for p in (_text(p) for p in w.find_all("p")) if p]
            if len(ps) >= 2:
                value, label = ps[0], ps[1]
                if "(" in label:
                    continue  # header tile: "Renault Logan" / "1 Generation Restyling (2008 - 2015)"
                if label in YES_NO:  # "Cleared Customs" / "Yes" is label / value
                    label, value = value, label
                # Later values win: the top tile has Model="Renault Logan", the tile below Model="Logan".
                car.details[label] = value
            elif len(ps) == 1:
                # Every feature is listed; the ones the car lacks sit in a "disabled" container.
                parent = w.parent
                if parent is not None and "disabled" not in (parent.get("class") or []):
                    car.features.append(ps[0])  # "Air conditioner", "Heated seats", ...

        car.year = _to_int(car.details.get("Year", "")) or car.year
        if car.year is None and (m := re.search(r"\b(19\d\d|20\d\d)\b", car.title)):
            car.year = int(m.group(1))
        car.mileage, car.mileage_km = parse_mileage(car.details.get("Mileage") or car.card_details)

        page_text = soup.get_text(" ", strip=True)
        if m := re.search(r"Posted\s+([\d.]+(?:,\s*[\d:]+)?)", page_text):
            car.posted = m.group(1)
        if m := re.search(r"Renewed\s+([\d.]+(?:,\s*[\d:]+)?)", page_text):
            car.renewed = m.group(1)

        seen, photos = set(), []
        for folder, img_id in IMG_RE.findall(str(soup)):
            if img_id not in seen:
                seen.add(img_id)
                photos.append(f"https://img.list.am/f/{folder}/{img_id}.webp")
        car.photos = photos
        car.scraped = True

    def scrape_item(self, car: Car) -> Car:
        soup, _ = self.get(car.url)
        if soup is not None:
            self.parse_item(soup, car)
        self.sleep()
        return car


# ---------- storage ----------
def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass  # a line cut off by Ctrl+C
    return out


class JsonlWriter:
    def __init__(self, path: Path, mode: str = "a"):
        self.f = path.open(mode, encoding="utf-8")
        self.lock = threading.Lock()

    def write(self, car: Car) -> None:
        with self.lock:
            self.f.write(json.dumps(asdict(car), ensure_ascii=False) + "\n")
            self.f.flush()

    def close(self) -> None:
        self.f.close()


FIXED_COLUMNS = [
    "item_id", "url", "category", "category_name", "title", "price", "price_value", "currency", "year", "mileage", "mileage_km",
    "location", "district", "dealer", "seller", "tag", "posted", "renewed",
    "price_vs_similar", "avg_similar_price", "card_details", "breadcrumb",
]


def export(cars: list[Car], out_dir: Path, keys: list[str] | None = None) -> None:
    """cars.csv/json with everything, plus cars_<category>.csv/json per category if there are several.

    Only ads from the selected categories (default: all four) are exported; anything else
    (e.g. a promoted ad from another section, or an --item from elsewhere) is dropped.
    """
    keys = keys or list(CATEGORIES)
    outside = [c for c in cars if c.category not in keys]
    if outside:
        log(f"Skipping {len(outside):,} ad(s) not in {', '.join(keys)}: "
            + ", ".join(c.item_id for c in outside[:10]) + (" ..." if len(outside) > 10 else ""))
    cars = [c for c in cars if c.category in keys]
    if not cars:
        log("Nothing to export.")
        return
    write_files(cars, out_dir / "cars.csv")
    if len(keys) == 1:
        return  # one section per folder: cars.csv already is that section
    for key in keys:
        part = [c for c in cars if c.category == key]
        if part:
            write_files(part, out_dir / f"cars_{key}.csv")


def write_files(cars: list[Car], csv_path: Path) -> None:
    detail_cols: list[str] = []
    for c in cars:
        for k in c.details:
            if k not in detail_cols:
                detail_cols.append(k)

    json_path = csv_path.with_suffix(".json")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        cols = FIXED_COLUMNS + ["price_history"] + detail_cols + ["features", "photo_count", "photos", "description"]
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        for c in cars:
            d = asdict(c)
            row = {k: d[k] for k in FIXED_COLUMNS}
            row["price_history"] = " ; ".join(c.price_history)
            row.update({k: c.details.get(k, "") for k in detail_cols})
            row["features"] = ", ".join(c.features)
            row["photo_count"] = len(c.photos)
            row["photos"] = " ".join(c.photos)
            row["description"] = c.description
            writer.writerow(row)

    with json_path.open("w", encoding="utf-8") as f:
        json.dump([asdict(c) for c in cars], f, ensure_ascii=False, indent=1)
    log(f"Exported {len(cars):,} cars -> {csv_path} and {json_path.name}")


def load_results(out_dir: Path) -> dict[str, Car]:
    """Latest record per item from cars.jsonl."""
    return {d["item_id"]: Car.from_dict(d) for d in read_jsonl(out_dir / "cars.jsonl")}


# ---------- main ----------
def build_filters(args) -> dict:
    f: dict = {}
    if args.brand:
        f["bid"] = args.brand
    if args.year_from:
        f["_a2_1"] = args.year_from
    if args.year_to:
        f["_a2_2"] = args.year_to
    if args.price_from or args.price_to:
        f["price1"] = args.price_from or 0
        f["price2"] = args.price_to or MAX_PRICE_USD
        f["crc"] = 1  # USD
    return f


def build_index(scraper: ListAmCars, args, out_dir: Path) -> list[Car]:
    """Collect listing cards for every selected category (saved per category, reused on resume)."""
    all_cars: list[Car] = []
    for key in args.category:
        cat_id, name, name_am = CATEGORIES[key]
        scraper.use_category(key)
        index_path = out_dir / f"index_{key}.jsonl"
        done_path = out_dir / f"index_{key}.done"
        log(f"\n=== {name} / {name_am}  ({BASE_URL}/category/{cat_id}) ===")

        if index_path.exists() and done_path.exists() and not args.refresh_index:
            cars = [Car.from_dict(d) for d in read_jsonl(index_path)]
            log(f"Using saved index: {len(cars):,} listings ({index_path}). Use --refresh-index to re-crawl.")
            all_cars.extend(cars[: args.limit] if args.limit else cars)
            continue

        log("Phase 1: collecting listings from all pages")
        slices = scraper.plan_slices(build_filters(args))
        seen: set[str] = set()
        cars: list[Car] = []
        writer = JsonlWriter(index_path, "w")
        done_path.unlink(missing_ok=True)

        def on_cars(new: list[Car]) -> bool:
            for c in new:
                writer.write(c)
            cars.extend(new)
            return bool(args.limit and len(cars) >= args.limit)  # True = stop crawling

        try:
            for i, f in enumerate(slices, 1):
                log(f"  slice {i}/{len(slices)}: {f or 'all'}")
                scraper.crawl_slice(f, seen, on_cars)
                if args.limit and len(cars) >= args.limit:
                    break
        finally:
            writer.close()
        if not args.limit:
            done_path.write_text(str(len(cars)))
        log(f"{name}: {len(cars):,} listings")
        all_cars.extend(cars[: args.limit] if args.limit else cars)

    log(f"\nIndex complete: {len(all_cars):,} listings in {len(args.category)} categor{'y' if len(args.category) == 1 else 'ies'}")
    return all_cars


def scrape_details(scraper: ListAmCars, cars: list[Car], out_dir: Path, workers: int) -> None:
    results_path = out_dir / "cars.jsonl"
    for round_no in (1, 2):  # round 2 retries pages that failed in round 1
        done = {cid for cid, c in load_results(out_dir).items() if c.scraped}
        todo = [Car.from_dict(asdict(c)) for c in cars if c.item_id not in done]
        if round_no == 1:
            log(f"Phase 2: item pages — {len(done):,} already done, {len(todo):,} to go, {workers} worker(s)")
        elif todo:
            log(f"Retrying {len(todo):,} failed item page(s)")
        if not todo:
            return

        writer = JsonlWriter(results_path)
        start, n, failed = time.time(), 0, 0
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(scraper.scrape_item, c) for c in todo]
                for fut in as_completed(futures):
                    car = fut.result()
                    writer.write(car)
                    n += 1
                    failed += not car.scraped
                    rate = n / max(time.time() - start, 1e-6)
                    eta = (len(todo) - n) / rate / 60
                    status = "" if car.scraped else "  [FAILED]"
                    log(f"  [{n:,}/{len(todo):,} ~{eta:.0f} min left] {car.item_id} {car.price:>12}  "
                        f"{car.title[:50]}  ({len(car.details)} fields, {len(car.photos)} photos){status}")
        except KeyboardInterrupt:
            log("\nInterrupted — progress is saved. Run the same command again to resume.")
            raise
        finally:
            writer.close()
        if not failed:
            return
    log(f"{failed:,} item page(s) still failed (removed ads or network); run again to retry them.")


def main(section: str | None = None) -> None:
    """Command-line entry point. With `section` (used by the scrape_<section>_cars.py scripts)
    only that one section is scraped, into data/<section> by default, and --category is not offered."""
    if section is None:
        p = argparse.ArgumentParser(description="Scrape cars from List.am (all pages + full details)")
        p.add_argument("--category", action="append", choices=list(CATEGORIES),
                       help="Which section to scrape (repeatable). Default: all four — "
                            + ", ".join(f"{k} ({v[0]})" for k, v in CATEGORIES.items()))
        default_out = "data"
    else:
        cat_id, name, _ = CATEGORIES[section]
        p = argparse.ArgumentParser(
            description=f"Scrape List.am '{name}' ({BASE_URL}/category/{cat_id}): all pages + full details")
        default_out = f"data/{section}"
    p.add_argument("--out-dir", default=default_out, help=f"Output folder (default: {default_out})")
    p.add_argument("--workers", type=int, default=3, help="Parallel item-page downloads (default 3)")
    p.add_argument("--delay", type=float, nargs=2, default=(1.0, 2.5), metavar=("MIN", "MAX"),
                   help="Random pause per request, per worker, in seconds (default 1.0 2.5)")
    p.add_argument("--no-details", action="store_true", help="Only collect listing cards, skip item pages")
    p.add_argument("--refresh-index", action="store_true", help="Re-crawl listing pages even if index exists")
    p.add_argument("--export-only", action="store_true", help="Just rebuild cars.csv/json from cars.jsonl")
    p.add_argument("--limit", type=int, help="Stop after this many listings per category (for testing)")
    p.add_argument("--item", action="append", help="Scrape only these item IDs or URLs (repeatable)")
    p.add_argument("--brand", type=int, help="Brand ID (bid), e.g. Tesla=85")
    p.add_argument("--year-from", type=int)
    p.add_argument("--year-to", type=int)
    p.add_argument("--price-from", type=int, help="Min price, USD")
    p.add_argument("--price-to", type=int, help="Max price, USD")
    args = p.parse_args()
    args.category = [section] if section else (args.category or list(CATEGORIES))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    scraper = ListAmCars(delay=tuple(args.delay))

    if args.export_only:
        export(list(load_results(out_dir).values()), out_dir, args.category)
        return

    if args.item:
        cars = []
        for raw in args.item:
            m = re.search(r"(\d{6,})", raw)
            if not m:
                log(f"[skip] not an item ID or URL: {raw}")
                continue
            cars.append(Car(item_id=m.group(1), url=f"{BASE_URL}/en/item/{m.group(1)}"))
        scrape_details(scraper, cars, out_dir, args.workers)
        results = load_results(out_dir)
        export([results[c.item_id] for c in cars if c.item_id in results], out_dir, args.category)
        return

    try:
        cars = build_index(scraper, args, out_dir)  # --limit is applied per category
        if args.no_details:
            export(cars, out_dir, args.category)
            return
        scrape_details(scraper, cars, out_dir, args.workers)
    except KeyboardInterrupt:
        sys.exit(130)

    # Export in index order; fall back to the card data for items whose page failed.
    results = load_results(out_dir)
    export([results.get(c.item_id, c) for c in cars], out_dir, args.category)


if __name__ == "__main__":
    main()
