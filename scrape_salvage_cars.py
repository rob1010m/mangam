"""
List.am — Salvage Cars for Parts (https://www.list.am/category/188): every ad, all pages, full details.

Output in data/salvage/: cars.csv + cars.json (index_salvage.jsonl and cars.jsonl are working files).
Stop any time with Ctrl+C; running the same command again resumes.

    python scrape_salvage_cars.py --limit 20 --out-dir test_salvage   # quick test
    python scrape_salvage_cars.py                                     # everything
    python scrape_salvage_cars.py --no-details                        # listing cards only (fast)
    python scrape_salvage_cars.py --help                              # all options

All the scraping logic lives in listam_cars.py.
"""

from listam_cars import main

if __name__ == "__main__":
    main(section="salvage")
