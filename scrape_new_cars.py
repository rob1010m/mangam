"""
List.am — New Cars (https://www.list.am/category/1473): every ad, all pages, full details.

Output in data/new/: cars.csv + cars.json (index_new.jsonl and cars.jsonl are working files).
Stop any time with Ctrl+C; running the same command again resumes.

    python scrape_new_cars.py --limit 20 --out-dir test_new   # quick test
    python scrape_new_cars.py                                     # everything
    python scrape_new_cars.py --no-details                        # listing cards only (fast)
    python scrape_new_cars.py --help                              # all options

All the scraping logic lives in listam_cars.py.
"""

from listam_cars import main

if __name__ == "__main__":
    main(section="new")
