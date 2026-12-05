# mangam

## List.am cars scrapers

One script per section of https://www.list.am/category/687 (Cars). Each one scrapes every ad
in its section (all pages) plus the full details of each car:

| Script | Section | List.am ID | Output folder |
|---|---|---|---|
| `scrape_used_cars.py` | Վազքով մեքենաներ (Cars with Mileage) | [1472](https://www.list.am/category/1472) | `data/used/` |
| `scrape_new_cars.py` | Նոր մեքենաներ (New Cars) | [1473](https://www.list.am/category/1473) | `data/new/` |
| `scrape_salvage_cars.py` | Վթարված մեքենաներ որպես պահեստամաս (Salvage Cars for Parts) | [188](https://www.list.am/category/188) | `data/salvage/` |
| `scrape_auction_cars.py` | Ավտոմեքենաներ աճուրդներից (Cars from Auctions) | [124](https://www.list.am/category/124) | `data/auction/` |

Used + New together are the whole "Passenger Cars" section (23). Ads from any other section
are dropped (checked via each ad's breadcrumb). All the logic is in `listam_cars.py`; the four
scripts just pick the section.

List.am serves at most 250 pages (~25k ads) per search, so big sections (Used, ~71k ads) are
split into year ranges (and price ranges if needed) using the ad count List.am reports, then
every page of each slice is crawled.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

.venv/bin/python scrape_new_cars.py --limit 20 --out-dir test   # quick test
.venv/bin/python scrape_used_cars.py                            # everything in that section
.venv/bin/python scrape_salvage_cars.py --no-details            # listing cards only (fast)
.venv/bin/python scrape_used_cars.py --brand 85 --year-from 2020 # filtered
.venv/bin/python scrape_auction_cars.py --help                  # all options

.venv/bin/python listam_cars.py                                 # all four sections into data/
```

Output per section folder: `cars.csv` / `cars.json`. Working files: `index_<section>.jsonl`
(listing cards) and `cars.jsonl` (details, appended live). Stop any time with Ctrl+C;
re-running the same command resumes where it stopped.
