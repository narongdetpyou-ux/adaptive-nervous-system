"""Run OCR-D and check OCR against human transcriptions on development pages only."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import resource
import shutil
import subprocess
from time import perf_counter

from dinglehopper.cli import character_error_rate_n, extract
from ocrd import Resolver
from tesserocr import tesseract_version


ROOT = Path(__file__).resolve().parent
STAGES = (
    ('binarize', 'ocrd-tesserocr-binarize', 'OCR-D-IMG', 'OCR-D-BIN', ()),
    ('layout', 'ocrd-tesserocr-segment', 'OCR-D-BIN', 'OCR-D-SEG',
     ('-P', 'find_tables', 'false', '-P', 'shrink_polygons', 'true')),
    ('recognize', 'ocrd-tesserocr-recognize', 'OCR-D-SEG', 'OCR-D-OCR',
     ('-P', 'model', 'Fraktur', '-P', 'segmentation_level', 'none', '-P', 'textequiv_level', 'line')),
)


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def verify_manifest(data):
    manifest = json.loads((data / 'manifest.json').read_text())
    protocol = json.loads((ROOT / 'protocol.json').read_text())
    receipt = json.loads((ROOT / 'source_receipt.json').read_text())
    expected = {work['ppn']: work['page_count'] for work in receipt['development']['works']}
    works = defaultdict(list)
    if manifest['partition'] != 'development' or manifest['validation_members_read'] != 0:
        raise ValueError('Expected a development-only extraction')
    if (manifest['archive_md5'] != protocol['source']['published_archive_md5']
            or manifest['source_doi'] != protocol['source']['doi']):
        raise ValueError('Unexpected source archive')
    for page in manifest['pages']:
        works[page['ppn']].append(page)
    if {ppn: len(pages) for ppn, pages in works.items()} != expected or any(
        len({page['page'] for page in pages}) != len(pages) for pages in works.values()
    ):
        raise ValueError('The manifest must contain exactly the declared development works and page counts')
    for ppn, pages in works.items():
        for page in pages:
            for kind, area in (('tif', 'images'), ('xml', 'reference')):
                path = Path(area, ppn, f'{page["page"]:08}.{kind}')
                if str(path) != page[kind]['file'] or digest(data / path) != page[kind]['sha256']:
                    raise ValueError(f'Unexpected input file or digest: {path}')
    return manifest, works


def run_stage(directory, stage):
    name, processor, group_in, group_out, config = stage
    command = [processor, '-m', 'mets.xml', '-I', group_in, '-O', group_out, *config]
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = perf_counter()
    with (directory / f'{name}.log').open('wb') as log:
        subprocess.run(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT, timeout=900, check=True)
    elapsed = perf_counter() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return {'wall_seconds': round(elapsed, 6), 'child_cpu_seconds': round(cpu, 6)}


def page_id(page):
    return f'P{page["page"]:08}'


def check_outputs(data, output, directory, pages):
    completed = Resolver().workspace_from_url(str(directory / 'mets.xml'))
    files = list(completed.mets.find_files(fileGrp='OCR-D-OCR'))
    if len(files) != len(pages) or {file.pageId for file in files} != {page_id(page) for page in pages}:
        raise ValueError(f'OCR output does not match the input page inventory for {directory.name}')
    by_id = {file.pageId: file for file in files}
    results = []
    for page in pages:
        file = directory / by_id[page_id(page)].local_filename
        gt = extract(str(data / page['xml']['file']), textequiv_level='line')
        prediction = extract(str(file), textequiv_level='line')
        cer, n_chars = character_error_rate_n(gt, prediction)
        if n_chars:
            edits = round(cer * n_chars)
        else:
            # With an empty reference, all predicted graphemes are insertions.
            _, edits = character_error_rate_n(prediction, gt)
        results.append({
            'page': page['page'], 'ocr_sha256': digest(file), 'reference_sha256': page['xml']['sha256'],
            'ocr_path': str(file.relative_to(output)), 'cer': cer if n_chars else None,
            'character_edits': edits, 'cer_denominator': n_chars,
        })
    return results


def run_work(job):
    data, output, ppn, workspace_id, pages = job
    directory = output / workspace_id
    workspace = Resolver().workspace_from_nothing(str(directory))
    img = directory / 'OCR-D-IMG'
    img.mkdir()
    for page in pages:
        pid = page_id(page)
        name = f'OCR-D-IMG/{pid}.tif'
        shutil.copyfile(data / page['tif']['file'], directory / name)
        workspace.add_file(
            'OCR-D-IMG', page_id=pid, file_id=f'OCR-D-IMG_{pid}', local_filename=name, mimetype='image/tiff',
        )
    workspace.save_mets()

    durations = {stage[0]: run_stage(directory, stage) for stage in STAGES}
    results = check_outputs(data, output, directory, pages)
    print(f'{workspace_id}: {len(results)} PAGE-XML outputs checked', flush=True)
    return {'ppn': ppn, 'workspace': workspace_id, 'durations': durations, 'pages': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('development', type=Path)
    parser.add_argument('tessdata', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--jobs', type=int, choices=(1, 2, 3, 4), default=4)
    parser.add_argument('--work', action='append', help='Run only the selected development PPNs')
    parser.add_argument('--workspace-page-limit', type=int, help='Split development output into smaller METS workspaces')
    args = parser.parse_args()
    if args.workspace_page_limit is not None and args.workspace_page_limit < 1:
        parser.error('--workspace-page-limit must be positive')
    data, tessdata, output = (p.resolve() for p in (args.development, args.tessdata, args.output))
    manifest, works = verify_manifest(data)
    if args.work:
        if len(set(args.work)) != len(args.work) or not set(args.work) <= works.keys():
            parser.error('--work must select unique development PPNs')
        works = {ppn: works[ppn] for ppn in args.work}
    for _, processor, *_ in STAGES:
        if shutil.which(processor) is None:
            raise FileNotFoundError(f'Activate the OCR-D environment: {processor} not found')

    cpus = sorted(os.sched_getaffinity(0))[:4]
    if len(cpus) != 4:
        raise ValueError('Development timing expects four allowed logical CPUs')
    os.sched_setaffinity(0, cpus)
    os.environ.update(TESSDATA_PREFIX=str(tessdata), OMP_THREAD_LIMIT='1', OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
                      MKL_NUM_THREADS='1')
    models = {file.name: digest(file) for file in sorted(tessdata.glob('*.traineddata'))}
    if 'Fraktur.traineddata' not in models or 'osd.traineddata' not in models:
        raise ValueError('The development configuration requires Fraktur and osd models')
    output.mkdir(parents=True)
    jobs = []
    for ppn, pages in sorted(works.items()):
        size = args.workspace_page_limit or len(pages)
        for start in range(0, len(pages), size):
            workspace_id = f'{ppn}-{1 + start // size:03}' if size < len(pages) else ppn
            jobs.append((data, output, ppn, workspace_id, pages[start:start + size]))
    started = perf_counter()
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(run_work, jobs))
    duration = perf_counter() - started
    results_pages = [page for work in results for page in work['pages']]
    denominator = sum(page['cer_denominator'] for page in results_pages)
    aggregate = sum(page['character_edits'] for page in results_pages)
    summary = {
        'experiment': 'development_quality_and_runtime',
        'proof_status': 'NOT_EVALUATED',
        'archive_sha256': manifest['archive_sha256'],
        'validation_members_read': 0,
        'host': {'kernel': platform.release(), 'machine': platform.machine(),
                 'python': platform.python_version(), 'cpus': cpus,
                 'cgroup_mount_visible': Path('/sys/fs/cgroup').is_dir(), 'stage_quotas_applied': False},
        'versions': {name: version(name) for name in ('ocrd', 'ocrd-tesserocr', 'tesserocr', 'dinglehopper')},
        'native_tesseract': tesseract_version().splitlines()[0],
        'model_sha256': models,
        'stages': {name: [tool, '-I', group_in, '-O', group_out, *config]
                   for name, tool, group_in, group_out, config in STAGES},
        'jobs': args.jobs, 'workspace_page_limit': args.workspace_page_limit,
        'works_completed': len({work['ppn'] for work in results}), 'workspaces_completed': len(results),
        'pages_completed': len(results_pages),
        'wall_seconds_including_setup_and_scoring': round(duration, 6),
        'development_cer': aggregate / denominator if denominator else None,
        'cer_denominator': denominator, 'results_by_work': results,
    }
    (output / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n')
    print(json.dumps({key: summary[key] for key in ('works_completed', 'pages_completed', 'development_cer')}))


if __name__ == '__main__':
    main()
