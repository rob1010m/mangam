"""
List.am — Cars from Auctions (https://www.list.am/category/124): every ad, all pages, full details.

Output in data/auction/: cars.csv + cars.json (index_auction.jsonl and cars.jsonl are working files).
Stop any time with Ctrl+C; running the same command again resumes.

    python scrape_auction_cars.py --limit 20 --out-dir test_auction   # quick test
    python scrape_auction_cars.py                                     # everything
    python scrape_auction_cars.py --no-details                        # listing cards only (fast)
    python scrape_auction_cars.py --help                              # all options

All the scraping logic lives in listam_cars.py.
"""

from listam_cars import main

if __name__ == "__main__":
    main(section="auction")
