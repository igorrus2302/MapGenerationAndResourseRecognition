"""Export each measured grid point from observations.json as a CSV record."""

import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from geo_map.observations.surface_grid import FIELDS, iter_grid_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    parser.add_argument("csv_output", type=Path)
    parser.add_argument("--channel", choices=FIELDS, action="append", help="Без фильтра выгружаются все каналы")
    args = parser.parse_args()
    with args.observations.open(encoding="utf-8") as source:
        grid = json.load(source).get("surface_grid", {})
    channels = grid.get("channels", {})
    names = args.channel or list(channels)
    if not names or any("values" not in channels.get(name, {}) for name in names):
        parser.error("Нужна полная сетка наблюдений с запрошенными каналами")
    if args.observations.resolve() == args.csv_output.resolve():
        parser.error("Для CSV требуется отдельный выходной файл")
    with args.csv_output.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.writer(destination)
        writer.writerow(["x_m", "y_m", *(channels[name]["field"] for name in names)])
        writer.writerows(iter_grid_rows(grid, names))


if __name__ == "__main__":
    main()
