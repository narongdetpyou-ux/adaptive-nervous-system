"""Recompute OCR-D development coverage, output hashes and CER from saved workspaces."""

import argparse
from decimal import Decimal, ROUND_HALF_EVEN
from hashlib import sha256
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from ocrd import Resolver
from run_ocr_development import STAGES, check_outputs, page_id, verify_manifest


PROFILE = re.compile(r"Executing processor '[^']+' took ([0-9.]+)s \(wall\) ([0-9.]+)s \(CPU\)")
ORIENTATION_QUANTUM = Decimal('0.00001')


def canonical_output(path, *, normalize_orientation=False):
    root = ET.parse(path).getroot()
    for child in list(root):
        if child.tag.rsplit('}', 1)[-1] == 'Metadata':
            root.remove(child)
    if normalize_orientation:
        for node in root.iter():
            angle = node.get('orientation')
            if angle is None:
                continue
            value = Decimal(angle).quantize(ORIENTATION_QUANTUM, rounding=ROUND_HALF_EVEN)
            node.set('orientation', format(value.copy_abs() if value.is_zero() else value, 'f'))
    xml = ET.canonicalize(ET.tostring(root, encoding='unicode'))
    return sha256(xml.encode()).hexdigest()


def durations(workspace):
    result = {}
    for stage, *_ in STAGES:
        logs = (workspace / f'{stage}.log').read_text(errors='replace')
        elapsed = PROFILE.findall(logs)
        if len(elapsed) != 1:
            raise ValueError(f'Missing or duplicate timing for {workspace.name}/{stage}')
        wall, cpu = map(float, elapsed[0])
        result[stage] = {'processor_wall_seconds': wall, 'processor_cpu_seconds': cpu}
    return result


def inspect_work(data, run, ppn, expected, sharded):
    remaining = {page_id(page): page for page in expected}
    workspaces = sorted(run.glob(f'{ppn}-*')) if sharded else [run / ppn]
    output_pages = []
    workspace_times = []
    for workspace in workspaces:
        completed = Resolver().workspace_from_url(str(workspace / 'mets.xml'))
        ids = [file.pageId for file in completed.mets.find_files(fileGrp='OCR-D-OCR')]
        if not ids or len(set(ids)) != len(ids) or not remaining.keys() >= set(ids):
            raise ValueError(f'Missing, duplicate, or unexpected page ID in {workspace.name}')
        for row in check_outputs(data, run, workspace, [remaining[pid] for pid in ids]):
            page = remaining.pop(page_id(row))
            row.update(image_sha256=page['tif']['sha256'],
                       ocr_canonical_sha256=canonical_output(run / row['ocr_path']))
            output_pages.append(row)
        workspace_times.append({'workspace': workspace.name, 'durations': durations(workspace)})
    if remaining:
        raise ValueError(f'Incomplete OCR result for {ppn}: {sorted(remaining)}')
    return {'ppn': ppn, 'layout': 'sharded' if sharded else 'single_workspace',
            'pages': sorted(output_pages, key=lambda page: page['page']), 'workspaces': workspace_times}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('development', type=Path)
    parser.add_argument('regular_run', type=Path)
    parser.add_argument('--sharded-run', type=Path)
    parser.add_argument('--sharded-work')
    args = parser.parse_args()
    if (args.sharded_run is None) != (args.sharded_work is None):
        parser.error('--sharded-run and --sharded-work must be supplied together')
    data, regular = args.development.resolve(), args.regular_run.resolve()
    manifest, expected = verify_manifest(data)
    if args.sharded_work is not None and args.sharded_work not in expected:
        parser.error('The sharded work must be in the declared development partition')
    works = [
        inspect_work(data, args.sharded_run.resolve(), ppn, pages, True) if ppn == args.sharded_work
        else inspect_work(data, regular, ppn, pages, False)
        for ppn, pages in sorted(expected.items())
    ]
    pages = [page for work in works for page in work['pages']]
    edits = sum(row['character_edits'] for row in pages)
    length = sum(row['cer_denominator'] for row in pages)
    print(json.dumps({
        'status': 'DEVELOPMENT_COMPLETE', 'proof_status': 'NOT_EVALUATED',
        'source_doi': manifest['source_doi'], 'archive_sha256': manifest['archive_sha256'],
        'validation_members_read': 0, 'work_count': len(works), 'pages_checked': len(pages),
        'character_edits': edits, 'reference_graphemes': length,
        'development_cer': edits / length if length else None, 'works': works,
    }, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
