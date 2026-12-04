"""Read the local Mosaic runner's versioned input format."""
import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
FITS_SUFFIX = {'.fits', '.fit', '.fts'}


@dataclass(frozen=True)
class Product:
    key: str
    frames: tuple[Path, ...]
    ra: float
    dec: float
    pixels: int
    width: float


@dataclass(frozen=True)
class Request:
    id: str
    at: float
    products: tuple[str, ...]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_sha256(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def identifier(value, field):
    require(isinstance(value, str) and IDENTIFIER.fullmatch(value), f'Invalid {field}: {value!r}')
    return value


def number(value, field):
    require(type(value) in (int, float) and math.isfinite(value), f'{field} must be a finite number')
    return value


def read_manifest(path):
    manifest = json.loads(path.read_text())
    require(isinstance(manifest, dict) and manifest.get('version') == 1, 'Expected manifest version 1')
    products = {}
    source_hashes = {}
    for name, item in manifest['products'].items():
        identifier(name, 'product name')
        ra = number(item['ra_deg'], f'{name}.ra_deg')
        dec = number(item['dec_deg'], f'{name}.dec_deg')
        pixels = item['pixels']
        width = number(item['width_deg'], f'{name}.width_deg')
        require(0 <= ra < 360 and -90 <= dec <= 90 and 0 < width < 180, f'Invalid sky footprint for {name}')
        require(type(pixels) is int and pixels > 0, f'{name}.pixels must be a positive integer')
        require(isinstance(item['frames'], list) and item['frames'], f'{name}.frames must be a nonempty list')
        frames = tuple((path.parent / frame).absolute() for frame in item['frames'])
        require(len({frame.resolve() for frame in frames}) == len(frames), f'{name} uses duplicate frames')
        for frame in frames:
            require(frame.is_file() and frame.suffix.lower() in FITS_SUFFIX, f'Expected a local FITS file: {frame}')
            if frame not in source_hashes:
                source_hashes[frame] = file_sha256(frame)
        products[name] = Product(f'{name}-{pixels}', frames, ra, dec, pixels, width)
    require(isinstance(manifest['requests'], list) and manifest['requests'], 'requests must be a nonempty list')
    requests = []
    seen = set()
    for item in manifest['requests']:
        name = identifier(item['id'], 'request ID')
        at = number(item['at_seconds'], f'{name}.at_seconds')
        names = item['products']
        require(name not in seen and at >= 0, f'Duplicate request ID or negative arrival: {name}')
        require(isinstance(names, list) and names, f'{name}.products must be a nonempty list')
        require(all(n in products for n in names), f'{name} references an unknown product')
        requests.append(Request(name, at, tuple(names)))
        seen.add(name)
    requests.sort(key=lambda request: request.at)
    inputs = {
        name: [source_hashes[frame] for frame in product.frames]
        for name, product in products.items()
    }
    manifest_sha256 = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    return products, requests, {'manifest_sha256': manifest_sha256, 'input_sha256': inputs}
