"""Download a small, checksum-verified Mosaic demo and write an editable manifest."""
import argparse
import json
from pathlib import Path

from validate import CATALOG_PATH, fetch_frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    root = args.directory.resolve()
    inputs = root / 'inputs'
    inputs.mkdir(parents=True, exist_ok=True)
    catalog = json.loads(CATALOG_PATH.read_text())
    field = 'M104'
    frames = [row for row in catalog['frames'] if row['field'] == field]
    for row in frames:
        fetch_frame(inputs, row)
    ra, dec = catalog['fields'][field]
    products = {
        f'm104-{pixels}': {
            'frames': [f"inputs/{row['path']}" for row in frames],
            'ra_deg': ra, 'dec_deg': dec, 'width_deg': 0.20, 'pixels': pixels,
        } for pixels in (256, 640)
    }
    demo = {
        'version': 1, 'products': products,
        'requests': [
            {'id': 'small', 'at_seconds': 0, 'products': ['m104-256']},
            {'id': 'mixed', 'at_seconds': 0, 'products': ['m104-640', 'm104-256']},
            {'id': 'later', 'at_seconds': 1, 'products': ['m104-640']},
        ],
    }
    path = root / 'jobs.json'
    try:
        with path.open('x') as stream:
            json.dump(demo, stream, indent=2)
            stream.write('\n')
    except FileExistsError:
        print(f'Using existing manifest: {path}')
    else:
        print(f'Manifest: {path}')


if __name__ == '__main__':
    main()
