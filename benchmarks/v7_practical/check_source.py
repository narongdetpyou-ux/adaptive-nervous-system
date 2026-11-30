"""Verify the two published OCR-D metadata files and record the preregistered split."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
WORK_HEADER = 'PPN in the digitised collections of the Staatsbibliothek zu Berlin'
PAGE_PATH = re.compile(
    r'(?P<directory>[^/]+)/(?:OCR-D-IMG/OCR-D-IMG_(?P<tif>[0-9]+)\.tif'
    r'|OCR-D-GT-PAGE_(?P<xml>[0-9]+)\.xml)'
)


def checked_csv(path, declared):
    observed = sha256(path.read_bytes()).hexdigest()
    if observed != declared['sha256']:
        raise ValueError(f'Unexpected SHA-256 for {path.name}: {observed}')
    with path.open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))


def verify_source(listing_path, mapping_path, protocol):
    source = protocol['source']
    split = protocol['split']
    mapping_rows = checked_csv(mapping_path, source['ppn_mapping'])
    listing_rows = checked_csv(listing_path, source['listing'])
    mapping = {row['directory name in data publication']: row[WORK_HEADER] for row in mapping_rows}
    if len(mapping_rows) != source['works'] or len(mapping) != source['works'] or len(set(mapping.values())) != source['works']:
        raise ValueError('Expected one directory per archived SBB work')

    pages = {'tif': set(), 'xml': set()}
    aliases = source['listing_directory_aliases']
    aliases_seen = set()
    for row in listing_rows:
        match = PAGE_PATH.fullmatch(row['filename'])
        if match is None:
            raise ValueError(f'Unrecognized archive path: {row["filename"]}')
        directory = match['directory']
        mapped_directory = aliases.get(directory, directory)
        if mapped_directory not in mapping:
            raise ValueError(f'No PPN for archive path: {row["filename"]}')
        if directory in aliases:
            aliases_seen.add(directory)
        kind = 'tif' if match['tif'] else 'xml'
        pair = (mapping[mapped_directory], int(match[kind]))
        if pair in pages[kind]:
            raise ValueError(f'Duplicate {kind} for {pair}')
        pages[kind].add(pair)
    if pages['tif'] != pages['xml'] or len(pages['tif']) != source['pages']:
        raise ValueError('Expected one TIFF and one PAGE-XML for every listed page')
    if aliases_seen != aliases.keys():
        raise ValueError('A declared directory alias did not occur in the listing')
    counts = Counter(ppn for ppn, _ in pages['tif'])
    if Counter(counts.values()) != {4: 65, 39: 1, 49: 1}:
        raise ValueError('Unexpected number of pages per SBB work')

    def order(ppn):
        return sha256(f'{split["salt"]}:{ppn}'.encode()).hexdigest(), ppn

    small = sorted((ppn for ppn in counts if counts[ppn] == 4), key=order)
    development = sorted(
        small[:split['development_works'] - 1] + [ppn for ppn in counts if counts[ppn] == 49],
        key=order,
    )
    validation = sorted(set(counts) - set(development), key=order)
    size = split['works_per_validation_batch']
    if len(validation) != split['validation_works'] or len(validation) != split['validation_batches'] * size:
        raise ValueError('Validation works do not match the declared batch count')

    def works(ppns):
        return [{'ppn': ppn, 'page_count': counts[ppn]} for ppn in ppns]

    return {
        'source_doi': source['doi'],
        'verified_csv_sha256': {source[key]['filename']: source[key]['sha256'] for key in ('listing', 'ppn_mapping')},
        'listing_directory_aliases': aliases,
        'paired_page_paths': len(pages['tif']),
        'distinct_works': len(counts),
        'development': {'works': works(development), 'page_count': sum(counts[ppn] for ppn in development)},
        'validation': {
            'page_count': sum(counts[ppn] for ppn in validation),
            'batches': [
                {'id': f'sbb-{i // size + 1:02d}', 'works': works(validation[i:i + size])}
                for i in range(0, len(validation), size)
            ],
        },
        'validation_file_contents_checked': False,
        'ocr_benchmark_started': False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('listing', type=Path)
    parser.add_argument('mapping', type=Path)
    args = parser.parse_args()
    protocol = json.loads((ROOT / 'protocol.json').read_text())
    print(json.dumps(verify_source(args.listing, args.mapping, protocol), indent=2))


if __name__ == '__main__':
    main()
