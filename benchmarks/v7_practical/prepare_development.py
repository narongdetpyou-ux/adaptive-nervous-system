"""Verify the public archive and extract only the declared development images and transcriptions."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import zipfile

from check_source import PAGE_PATH, ROOT, WORK_HEADER, checked_csv, verify_source


def archive_hashes(path):
    md5 = hashlib.md5(usedforsecurity=False)
    sha256 = hashlib.sha256()
    with path.open('rb') as source:
        while chunk := source.read(1024 * 1024):
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest()


def members_by_path(archive, prefix):
    members = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        relative = info.filename
        if prefix and relative.startswith(prefix):
            relative = relative[len(prefix):]
        if relative in members:
            raise ValueError(f'Duplicate ZIP member: {relative}')
        members[relative] = info
    return members


def development_paths(listing, mapping, protocol, receipt):
    source = protocol['source']
    development = {work['ppn'] for work in receipt['development']['works']}
    directories = {
        row['directory name in data publication']: row[WORK_HEADER]
        for row in checked_csv(mapping, source['ppn_mapping'])
    }
    aliases = source['listing_directory_aliases']
    for row in checked_csv(listing, source['listing']):
        path = row['filename']
        fields = PAGE_PATH.fullmatch(path)
        directory = fields['directory']
        mapped = aliases.get(directory, directory)
        ppn = directories[mapped]
        if ppn in development:
            kind = 'tif' if fields['tif'] else 'xml'
            number = int(fields[kind])
            local = PurePosixPath('images' if kind == 'tif' else 'reference', ppn, f'{number:08}.{kind}')
            alternatives = (path,) if mapped == directory else (path, mapped + path[len(directory):])
            yield ppn, number, kind, local, alternatives


def prepare(zip_path, listing, mapping, output, protocol):
    receipt = verify_source(listing, mapping, protocol)
    if receipt != json.loads((ROOT / 'source_receipt.json').read_text()):
        raise ValueError('Source partition disagrees with the committed receipt')
    md5, sha256 = archive_hashes(zip_path)
    if md5 != protocol['source']['published_archive_md5']:
        raise ValueError('Archive MD5 does not match the publisher record')

    output.mkdir(parents=True)
    extracted = {}
    with zipfile.ZipFile(zip_path) as archive:
        prefix = Path(protocol['source']['archive']).stem + '/'
        members = members_by_path(archive, prefix)
        for ppn, number, kind, relative, alternatives in development_paths(listing, mapping, protocol, receipt):
            candidates = [members[key] for key in alternatives if key in members]
            if len(candidates) != 1:
                raise ValueError(f'Expected one ZIP entry for {ppn}, page {number}, {kind}')
            member = candidates[0]
            destination = output / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open('xb') as target:
                shutil.copyfileobj(source, target)
            with destination.open('rb') as source:
                digest = hashlib.file_digest(source, 'sha256').hexdigest()
            page = extracted.setdefault((ppn, number), {'ppn': ppn, 'page': number})
            page[kind] = {'file': str(relative), 'archive_member': member.filename,
                          'bytes': member.file_size, 'sha256': digest}
    if len(extracted) != receipt['development']['page_count'] or any(
        page.keys() != {'ppn', 'page', 'tif', 'xml'} for page in extracted.values()
    ):
        raise ValueError('Missing development images or transcriptions')
    manifest = {
        'source_doi': protocol['source']['doi'],
        'archive_md5': md5,
        'archive_sha256': sha256,
        'partition': 'development',
        'validation_members_read': 0,
        'pages': [extracted[key] for key in sorted(extracted)],
    }
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('archive', 'listing', 'mapping', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    protocol = json.loads((ROOT / 'protocol.json').read_text())
    record = prepare(args.archive, args.listing, args.mapping, args.output, protocol)
    print(json.dumps({'pages': len(record['pages']), 'archive_sha256': record['archive_sha256']}))


if __name__ == '__main__':
    main()
