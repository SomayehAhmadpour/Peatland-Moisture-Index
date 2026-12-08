"""Create one dashboard run per trained forecast site (a 100 m box around its point).

The 13 sites and their points come from data/forecast/sites.csv. Each run is the same
as "New analysis -> Point + box" in the dashboard and is written to output/.

Run from the repository root, e.g.:
    uv run python scripts/run_trained_sites.py                      # all sites, 2017 to today
    uv run python scripts/run_trained_sites.py --sites federseeried murnauer_moos
    uv run python scripts/run_trained_sites.py --start 2026-06-01 --end 2026-06-30   # a quick test
"""

import argparse
import csv
import time
from collections import Counter
from datetime import date
from pathlib import Path

from peat_ndwi.adhoc import point_config, run_and_write
from peat_ndwi.config import load_config

ROOT = Path(__file__).resolve().parent.parent
SITES_CSV = ROOT / "data" / "forecast" / "sites.csv"
TRAINING_NDWI = ROOT / "data" / "forecast" / "ndwi_all_sites.csv"
BASE_CONFIG = ROOT / "config" / "wurzacher_ried.yaml"  # the same quality settings as the dashboard
OUTPUT_DIR = ROOT / "output"
BOX_M = 100  # the box size used for the training data


def training_tiles() -> dict[str, str]:
    """The Sentinel-2 tile of each site in the training data, e.g. {"wildseemoor": "32UMU"}.

    A site near a tile edge is seen by two tiles. The pipeline would pick one by
    itself; using the training tile gives the same pixels, so the same NDWI values.
    """
    counts: dict[str, Counter] = {}
    with open(TRAINING_NDWI, newline="") as f:
        for row in csv.DictReader(f):
            tile = row["item_id"].split("_")[1].removeprefix("T")  # S2A_T32UMU_2023..._L2A -> 32UMU
            counts.setdefault(row["site_id"], Counter())[tile] += 1
    return {site: c.most_common(1)[0][0] for site, c in counts.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sites", nargs="*", help="site_ids to run (default: all)")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2017, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    with open(SITES_CSV, newline="") as f:
        sites = list(csv.DictReader(f))
    if args.sites:
        unknown = set(args.sites) - {s["site_id"] for s in sites}
        if unknown:
            parser.error(f"unknown site_id: {', '.join(sorted(unknown))}")
        sites = [s for s in sites if s["site_id"] in args.sites]

    base = load_config(BASE_CONFIG)
    tiles = training_tiles()
    for i, site in enumerate(sites, 1):
        print(f"[{i}/{len(sites)}] {site['name']}: {args.start} to {args.end} ...", flush=True)
        started = time.time()
        config = point_config(base, float(site["lat"]), float(site["lon"]), BOX_M, args.start, args.end, site["name"])
        config = config.model_copy(update={"mgrs_tile": tiles[site["site_id"]]})
        print(f"    tile {config.mgrs_tile}", flush=True)
        result, run_dir = run_and_write(config, OUTPUT_DIR)
        accepted = sum(o.status == "accepted" for o in result.observations)
        print(f"    done in {time.time() - started:.0f} s: {accepted}/{len(result.observations)} observations accepted "
              f"-> {run_dir.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
