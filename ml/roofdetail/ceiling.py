"""Pair both splitters on identical Dutch houses. This does not measure roofs in Vietnam."""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'backend')]
from ml.roofdetail import bench


def _line(results):
    columns = []
    for source, versions in results.items():
        scores = []
        for name, row in versions.items():
            n, m = row['true'], row['predicted']
            score = 2 * row['tp'] / (n + m) if n + m else 1.
            scores.append(f'{name} {score:.3f} ({m})')
        columns.append(f"{source} {n} / " + ', '.join(scores))
    return ' | '.join(columns)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('area', nargs='?', help='One area under lab/dev, e.g. eindhoven-1')
    parser.add_argument('--count', type=int, default=16, help='Houses per area')
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--roofsense', action='store_true')
    args = parser.parse_args()
    if args.count < 1:
        parser.error('--count must be positive')
    areas = sorted(p for p in (ROOT / 'lab/dev').iterdir() if (p / 'planes.json').is_file() and
                   (not args.area or p.name == args.area))
    if not areas:
        parser.error('No matching dev area')
    sources = ('exact', 'laser', 'roofsense') if args.roofsense else ('exact', 'laser')
    totals = {}
    start = time.monotonic()
    print('Hà Lan, chưa đo tại Việt Nam. Số mặt thật / F1 ở IoU 0,5 (số mặt dự đoán).')
    for area in areas:
        result = bench.compare(area, sources=sources, count=args.count, all_houses=args.all)
        rows = {}
        for source, versions in result['results'].items():
            for name, data in versions.items():
                row = data['total']
                rows.setdefault(source, {})[name] = row
                sums = totals.setdefault(source, {}).setdefault(name, dict(true=0, predicted=0, tp=0))
                for key in sums:
                    sums[key] += row[key]
        print(area.name, _line(rows), flush=True)
    print('Tất cả', _line(totals), f'({time.monotonic() - start:.1f}s)')


if __name__ == '__main__':
    main()
