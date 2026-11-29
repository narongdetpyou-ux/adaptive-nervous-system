"""Real Montage work for the three stages, reusing benchmarks/mosaic_v1/science.py unchanged.

Delivery adds a PNG preview (mViewer) and a gzip copy of the science FITS (challenge.json).
In live runs each external process first joins its stage's cgroups and then execs the tool,
so the kernel CPU limit applies to the tool itself. The group is chosen per thread.
"""
import hashlib
import os
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
V1 = ROOT.parent / 'mosaic_v1'
if str(V1) not in sys.path:
    sys.path.insert(0, str(V1))
import science  # noqa: E402  (mosaic_v1, unchanged)

PREVIEW = ('mViewer', '-ct', '1', '-gray', 'final/m.fits', '-1s', 'max', 'gaussian-log', '-out', 'final/preview.png')
COMPRESS = ('gzip', '-n', '-6', '-k', 'final/m.fits')
JOIN = 'for g in "$@"; do case "$g" in --) break;; esac; echo $$ > "$g/cgroup.procs"; done; while [ "$1" != "--" ]; do shift; done; shift; exec "$@"'
_local = threading.local()
_original_call = science.call


def set_groups(groups):
    """Cgroup directories the current thread's tools must join (None = no limit)."""
    _local.groups = tuple(groups) if groups else ()


def wrap(args):
    groups = getattr(_local, 'groups', ())
    return ('sh', '-c', JOIN, 'sh', *groups, '--', *args) if groups else tuple(args)


def _call(work, *args):
    return _original_call(work, *wrap(args))


science.call = _call  # science.project/background/finish now honour the thread's groups


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def project(name, work, i):
    science.project(name, work, i)


def background(name, work):
    science.background(name, work)


def coadd(name, work):
    return science.finish(name, work)


def preview(work):
    _call(work, *PREVIEW)


def compress(work):
    p = subprocess.run(wrap(COMPRESS), cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if p.returncode or p.stdout.strip():
        raise RuntimeError(f'{work}: gzip: {p.returncode} {p.stdout}')


def deliver(name, work):
    """Coadd, preview and compress; return the four delivery hashes."""
    science_hashes = coadd(name, work)
    preview(work)
    compress(work)
    return [*science_hashes, sha(work / 'final' / 'preview.png'), sha(work / 'final' / 'm.fits.gz')]


def make_work(path):
    science.make_work(path)


def data_root():
    return science.DATA, science.RUNS, os.environ.get('MOSAIC_DATA')
