"""Exercise bounded CPU/CUDA Mosaic dispatch on a development workload."""

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import fcntl
from importlib import metadata
import json
import os
from pathlib import Path
import resource
import shutil
from tempfile import TemporaryDirectory

from cuda_background import CudaBackground, DeviceError, correct_background, prepare_background
from cuda_queue import Cost, Dispatch, Limits, Reservations, Ticket, WorkCancelled
from manifest import FITS_SUFFIX, Product, Request, file_sha256, identifier, number, require
from physical_validation_preflight import probe_cgroup_memory, probe_nvidia_telemetry, read_memory_cgroup
from run import OUTPUTS, PROGRAMS, atomic_json, completed_records, science


def load_case(manifest):
    data = json.loads(manifest.read_text())
    require(isinstance(data, dict) and data.get('version') == 1, 'Expected manifest version 1')
    products, hashes, bad_products = {}, {}, {}
    frame_hashes, sizes = {}, {}
    for name, item in data['products'].items():
        identifier(name, 'product name')
        try:
            ra, dec, width = (number(item[field], field) for field in ('ra_deg', 'dec_deg', 'width_deg'))
            pixels = item['pixels']
            require(0 <= ra < 360 and -90 <= dec <= 90 and 0 < width < 180, 'Invalid sky footprint')
            require(type(pixels) is int and pixels > 0, 'pixels must be a positive integer')
            require(isinstance(item['frames'], list) and item['frames'], 'Expected nonempty frames')
            frames = tuple((manifest.parent / name).absolute() for name in item['frames'])
            require(len(set(frame.resolve() for frame in frames)) == len(frames), 'Duplicate frame')
            for frame in frames:
                require(frame.is_file() and frame.suffix.lower() in FITS_SUFFIX, f'Missing or invalid FITS: {frame}')
                if frame not in frame_hashes:
                    frame_hashes[frame] = file_sha256(frame)
                    sizes[frame] = frame.stat().st_size
            hashes[name] = [frame_hashes[frame] for frame in frames]
            require(item.get('frame_sha256', hashes[name]) == hashes[name], 'Input SHA-256 mismatch')
            products[name] = Product(f'{name}-{pixels}', frames, ra, dec, pixels, width)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            bad_products[name] = f'Invalid input for {name}: {exc}'

    tickets, seen = [], set()
    require(isinstance(data['requests'], list), 'Expected requests list')
    for item in data['requests']:
        name = identifier(item['id'], 'request ID')
        at = number(item['at_seconds'], 'arrival')
        names, eligible = item['products'], item.get('gpu_eligible', False)
        require(name not in seen and at >= 0, f'Duplicate request ID or negative arrival: {name}')
        require(isinstance(names, list) and names and all(n in data['products'] for n in names),
                f'Invalid products for {name}')
        require(type(eligible) is bool, 'gpu_eligible must be boolean')
        seen.add(name)
        request = Request(name, at, tuple(names))
        groups = (names[index:index + 2] for index in range(0, len(names), 2))
        costs = tuple(group_cost([products[n] for n in group], sizes)
                      if all(n in products for n in group) else Cost(0, 0, 0) for group in groups)
        tickets.append(Ticket(request, eligible, costs))
    tickets.sort(key=lambda row: row.request.at)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return products, tickets, {'manifest_sha256': digest, 'input_sha256': hashes}, bad_products


def make_reference(product, prepared, root):
    science.prepare_product(prepared / product.key, product.frames, product.ra, product.dec,
                            product.pixels, product.width, normalize_names=True)
    with TemporaryDirectory(dir=root) as directory:
        return science.reference(product.key, Path(directory) / 'reference', prepared=prepared)


class MosaicWork:
    def __init__(self, products, references, work, destination, backend, host_bytes, cancelled, flex_cpus):
        self.products = products
        self.references = references
        self.root = work
        self.prepared = work / 'prepared'
        self.destination = destination
        self.get_backend = backend
        self.backend = None
        self.host_bytes = host_bytes
        self.is_cancelled = cancelled
        self.flex_cpus = flex_cpus

    def cancelled(self, row):
        return self.is_cancelled(row.id)

    def guard(self, row):
        if self.cancelled(row):
            raise WorkCancelled(row.id)

    def free_vram(self):
        if self.backend is None:
            self.backend = self.get_backend()
        return self.backend.free_bytes()

    def close_gpu(self):
        self.backend = None

    @contextmanager
    def flex_affinity(self):
        # Linux affinity is per thread and is inherited by Montage children.
        previous = os.sched_getaffinity(0)
        os.sched_setaffinity(0, self.flex_cpus)
        try:
            yield
        finally:
            os.sched_setaffinity(0, previous)

    def directory(self, row):
        return self.root / 'requests' / row.id / f'group-{row.index}'

    def inputs(self, row):
        for offset, name in enumerate(row.group):
            if not isinstance(self.references[name], list):
                raise ValueError(self.references[name])
            yield name, self.products[name], self.directory(row) / str(row.index * 2 + offset)

    def prepare(self, row, log):
        with self.flex_affinity():
            self.prepare_group(row, log)

    def prepare_group(self, row, log):
        group = self.directory(row)
        shutil.rmtree(group, ignore_errors=True)
        for _, product, folder in self.inputs(row):
            self.guard(row)
            science.make_work(folder)
            for i in range(len(product.frames)):
                self.guard(row)
                science.project(product.key, folder, i, prepared=self.prepared)
            prepare_background(science, self.prepared / product.key / 'template.hdr', folder)
        log(row, 'prepared')

    def check_result(self, name, product, folder):
        hashes = science.finish(product.key, folder, prepared=self.prepared)
        require(hashes == self.references[name], f'FITS differs from independent CPU reference: {name}')
        return dict(product=name, sha256=hashes, index=int(folder.name))

    def cuda(self, row, log):
        with self.flex_affinity():
            return self.compute_group(row, log)

    def compute_group(self, row, log):
        results = []
        backend = self.backend
        for name, product, folder in self.inputs(row):
            self.guard(row)

            def event(stage, started, **details):
                log(row, stage, started_seconds=started, product=name, **details)
                self.guard(row)

            correct_background(folder, backend, max_pixels=product.pixels ** 2, event=event)
            results.append(self.check_result(name, product, folder))
        return self.stage_outputs(row, results)

    def cpu(self, row, log):
        results = []
        for name, product, folder in self.inputs(row):
            self.guard(row)
            results.append(dict(product=name, index=int(folder.name),
                                sha256=science.reference(product.key, folder, prepared=self.prepared)))
            require(results[-1]['sha256'] == self.references[name],
                    f'FITS differs from independent CPU reference: {name}')
        log(row, 'cpu_group_complete')
        return self.stage_outputs(row, results)

    def stage_outputs(self, row, results):
        result_directory = self.root / 'requests' / row.id / 'result'
        result_directory.mkdir(exist_ok=True)
        for result in results:
            index = str(result['index'])
            (self.directory(row) / index / 'final').rename(result_directory / index)
        shutil.rmtree(self.directory(row))
        return results

    def discard(self, row):
        try:
            shutil.rmtree(self.root / 'requests' / row.id)
        except FileNotFoundError:
            pass
        except OSError as exc:
            return str(exc)
        return None

    def publish(self, row, log):
        self.guard(row)
        folder = self.root / 'requests' / row.id / 'result'
        for index, result in enumerate(row.products):
            pair = folder / str(index)
            require([file_sha256(pair / name) for name in OUTPUTS] == result['sha256'],
                    f'Prepared result differs before publication: {row.id}/{index}')
        require(len(row.products) == len(row.request.products), f'Incomplete request: {row.id}')
        atomic_json(folder / 'request.json', dict(id=row.id, gpu_eligible=row.eligible,
                                                products=row.products))
        self.guard(row)
        folder.rename(self.destination / row.id)


def group_cost(products, input_sizes):
    # Two native float64 planes and room for their FITS serialization and
    # mapping. Reserve the whole group even though its images are processed
    # serially. Input sizes account for the CPU preparation working set.
    staging = sum(4 * 8 * p.pixels ** 2 for p in products)
    vram = max(2 * 8 * p.pixels ** 2 for p in products)
    host = staging + sum(input_sizes.get(frame, 0) for p in products for frame in p.frames)
    return Cost(host, staging, vram)


def process_cpu_seconds():
    usages = (resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN))
    return sum(usage.ru_utime + usage.ru_stime for usage in usages)


def run(manifest, output, limits, policy, *, backend, host_bytes, evidence_kind,
        cancelled=lambda _: False, device_environment=None, memory_snapshot=None):
    products, tickets, inputs, bad_products = load_case(manifest)
    requests = [row.request for row in tickets]
    affinity = os.sched_getaffinity(0)
    require(limits.cpu_slots <= len(affinity), 'CPU slots exceed the current CPU affinity')
    programs = {}
    for name in PROGRAMS:
        executable = shutil.which(name)
        require(executable, f'Montage program missing from PATH: {name}')
        programs[name] = file_sha256(Path(executable))

    source_hashes = {name: file_sha256(Path(__file__).with_name(name))
                     for name in ('cuda_runner.py', 'cuda_queue.py', 'cuda_background.py', 'manifest.py')}
    source_hashes['science.py'] = file_sha256(Path(science.__file__))
    identity = {
        **inputs, 'policy': policy, 'limits': asdict(limits), 'evidence_kind': evidence_kind,
        'cpus': sorted(affinity)[:limits.cpu_slots], 'implementation_sha256': source_hashes,
        'montage_sha256': programs,
        'device_environment': {k: v for k, v in (device_environment or {}).items() if k != 'cgroup'},
    }
    with locked_output(output, identity) as destination:
        reused = completed_records(destination, requests)
        pending = [row for row in tickets if row.id not in reused]
        return run_pending(output, destination, products, pending, reused, limits, policy,
                           backend, host_bytes, evidence_kind, cancelled, affinity,
                           bad_products, memory_snapshot)


@contextmanager
def locked_output(output, identity):
    output.mkdir(parents=True, exist_ok=True)
    with (output / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        configuration = output / 'run.json'
        if configuration.exists():
            require(json.loads(configuration.read_text()) == identity,
                    'Output belongs to different inputs or runtime settings')
        else:
            require(not any(p.name != '.lock' for p in output.iterdir()),
                    'Choose an empty output directory')
            atomic_json(configuration, identity)
        destination = output / 'requests'
        destination.mkdir(exist_ok=True)
        # A process stop can leave unpublished attempts behind.
        for attempt in output.glob('.work-*'):
            if attempt.is_dir() and not attempt.is_symlink():
                shutil.rmtree(attempt)
        yield destination


def run_pending(output, destination, products, tickets, reused, limits, policy,
                backend, host_bytes, evidence_kind, cancelled, affinity, bad_products, memory_snapshot):
    try:
        science.init_cpu(limits.cpu_slots)
        with TemporaryDirectory(prefix='.work-', dir=output) as directory:
            root = Path(directory)
            references = dict(bad_products)
            reservations = Reservations(limits)
            wanted = dict.fromkeys(n for row in tickets if not (row.eligible and any(
                map(reservations.oversized, row.costs))) for n in row.request.products)
            for name in wanted:
                if name in references:
                    continue
                try:
                    references[name] = make_reference(products[name], root / 'prepared', root)
                except (OSError, ValueError, RuntimeError) as exc:
                    references[name] = f'Reference unavailable for {name}: {exc}'
            flex_cpus = set(sorted(affinity)[limits.cpu_reserved:limits.cpu_slots])
            work = MosaicWork(products, references, root, destination, backend, host_bytes, cancelled, flex_cpus)
            cpu_before = process_cpu_seconds()
            dispatcher = Dispatch(limits, policy, work)
            results, events = dispatcher.run(tickets)
            summary = dict(evidence_kind=evidence_kind, policy=policy, clock='monotonic',
                           origin_seconds=dispatcher.origin, cpu_seconds=process_cpu_seconds() - cpu_before,
                           requests=[{**record, 'status': 'reused'} for record in reused.values()]
                           + [results[row.id] for row in tickets], events=events,
                           final_reservations=dispatcher.reservations.snapshot(),
                           reference_errors={k: v for k, v in references.items() if isinstance(v, str)})
    finally:
        os.sched_setaffinity(0, affinity)
    if memory_snapshot is not None:
        summary['cgroup_end'] = memory_snapshot()
    atomic_json(output / 'summary.json', summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--limits', required=True, type=Path, help='JSON arguments for cuda_queue.Limits')
    parser.add_argument('--policy', required=True, choices=('cpu-first', 'khamq'))
    parser.add_argument('--cuda-ordinal', default=0, type=int)
    parser.add_argument('--gpu-uuid', required=True)
    args = parser.parse_args()

    def backend():
        try:
            return CudaBackground(args.cuda_ordinal, args.gpu_uuid)
        except (ImportError, OSError) as exc:
            raise DeviceError(str(exc)) from exc

    try:
        limits = Limits(**json.loads(args.limits.read_text()))
        memory = probe_cgroup_memory()
        require(memory['status'] == 'READY', 'A readable cgroup v2 memory controller is required')
        require(memory['max_bytes'] is None or limits.host_bytes <= memory['max_bytes'],
                'Host budget exceeds the cgroup ceiling')
        nvidia = probe_nvidia_telemetry()
        device = next((d for d in nvidia.get('devices', []) if d['uuid'] == args.gpu_uuid), None)
        if device is not None:
            require(limits.vram_bytes <= device['vram_mib'] * 2**20, 'VRAM budget exceeds device capacity')

        def verified_backend():
            current = device
            if current is None:
                observed = probe_nvidia_telemetry()
                current = next((d for d in observed.get('devices', []) if d['uuid'] == args.gpu_uuid), None)
            if current is None:
                raise DeviceError('GPU UUID missing from NVIDIA telemetry')
            if limits.vram_bytes > current['vram_mib'] * 2**20:
                raise DeviceError('VRAM budget exceeds device capacity')
            return backend()

        package_versions = {}
        for package in ('numpy', 'astropy', 'cupy-cuda12x'):
            try:
                package_versions[package] = metadata.version(package)
            except metadata.PackageNotFoundError:
                package_versions[package] = None
        path = Path(memory['path'])
        report = run(args.manifest.resolve(), args.output.resolve(), limits, args.policy,
                     backend=verified_backend, host_bytes=lambda: int((path / 'memory.current').read_text()),
                     evidence_kind='cuda-development', memory_snapshot=lambda: read_memory_cgroup(path),
                     device_environment=dict(cgroup=memory, gpu=device, packages=package_versions))
    except (KeyError, OSError, ValueError, TypeError, RuntimeError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
    print(f"Recorded {len(report['requests'])} terminal requests at {args.output / 'summary.json'}")
    return int(any(row['status'] not in ('published', 'reused') for row in report['requests']))


if __name__ == '__main__':
    raise SystemExit(main())
