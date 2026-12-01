"""Freeze a development inventory of published NEXRAD archive objects."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import re
from time import sleep
from urllib.error import URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ENDPOINT = 'https://unidata-nexrad-level2.s3.amazonaws.com/'
DEVELOPMENT_START = datetime.fromisoformat('2026-12-01T12:00:00+00:00')
DEVELOPMENT_SECONDS = 3600
WINDOW_SECONDS = 300
NAMESPACE = '{http://s3.amazonaws.com/doc/2006-03-01/}'
SCAN_KEY = re.compile(r'\d{4}/\d{2}/\d{2}/([A-Z0-9]{4})/\1(\d{8}_\d{6})_V\d{2}(?:\.gz)?$')


def request(url, headers=None):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers=headers or {}), timeout=45) as response:
                return response.read(), response.headers
        except (OSError, URLError):
            if attempt == 2:
                raise
            sleep(2 ** attempt)


def listings(prefix):
    query = {'list-type': 2, 'prefix': prefix}
    while True:
        body, _ = request(ENDPOINT + '?' + urlencode(query))
        page = ElementTree.fromstring(body)
        yield from page.findall(NAMESPACE + 'Contents')
        if page.findtext(NAMESPACE + 'IsTruncated') != 'true':
            return
        token = page.findtext(NAMESPACE + 'NextContinuationToken')
        if not token or token == query.get('continuation-token'):
            raise ValueError('S3 returned an invalid continuation token')
        query['continuation-token'] = token


def inventory():
    start = DEVELOPMENT_START
    end = start + timedelta(seconds=DEVELOPMENT_SECONDS)
    object_count = 0
    qualifying = []
    incompatible = []
    for entry in listings(start.strftime('%Y/%m/%d/')):
        object_count += 1
        key = entry.findtext(NAMESPACE + 'Key')
        match = SCAN_KEY.fullmatch(key)
        if not match:
            continue
        published = datetime.fromisoformat(entry.findtext(NAMESPACE + 'LastModified'))
        if not start <= published < end:
            continue
        station, stamp = match.groups()
        scan = datetime.strptime(stamp, '%Y%m%d_%H%M%S').replace(tzinfo=start.tzinfo)
        event = {
            'key': key, 'station': station, 'scan_key_time_utc': scan.isoformat(),
            'archive_last_modified_utc': published.isoformat(),
            'offset_seconds': (published - start).total_seconds(),
            'etag': entry.findtext(NAMESPACE + 'ETag'),
            'size_bytes': int(entry.findtext(NAMESPACE + 'Size')),
        }
        lag = (published - scan).total_seconds()
        if not 0 <= lag <= 1800:
            incompatible.append(event)
        else:
            qualifying.append(event)
    if not qualifying or len({item['key'] for item in qualifying}) != len(qualifying):
        raise ValueError('Expected a nonempty inventory with unique object keys')
    qualifying.sort(key=lambda event: (event['offset_seconds'], event['key']))
    counts = Counter(int(item['offset_seconds']) // WINDOW_SECONDS for item in qualifying)
    peak = min(counts, key=lambda block: (-counts[block], block))
    return {
        'scope': 'development', 'endpoint': ENDPOINT, 'start_utc': start.isoformat(),
        'end_utc': end.isoformat(), 'listed_date_objects': object_count,
        'included_scan_objects': len(qualifying), 'excluded_timestamp_objects': incompatible,
        'stations': sorted({item['station'] for item in qualifying}),
        'window_seconds': WINDOW_SECONDS, 'selected_window_index': peak,
        'scan_count_by_window': [counts[i] for i in range(DEVELOPMENT_SECONDS // WINDOW_SECONDS)],
        'objects': qualifying,
    }


def selected(manifest, *, burst=False):
    window = manifest['selected_window_index']
    if burst:
        subwindows = Counter(int(item['offset_seconds']) // 5 for item in manifest['objects'])
        peak = min(subwindows, key=lambda index: (-subwindows[index], index))
        window = peak * 5 // manifest['window_seconds']
    start = window * manifest['window_seconds']
    for item in manifest['objects']:
        offset = item['offset_seconds'] - start
        if 0 <= offset < manifest['window_seconds']:
            yield item | {'release_seconds': offset}


def gather(manifest, output, *, burst=False):
    def save(item):
        name = item['key'].rsplit('/', 1)[-1]
        data, headers = request(ENDPOINT + quote(item['key'], safe='/'), {'If-Match': item['etag']})
        if (len(data) != item['size_bytes'] or headers.get('ETag') != item['etag']
                or parsedate_to_datetime(headers['Last-Modified']).isoformat()
                != item['archive_last_modified_utc']):
            raise ValueError(f'Archive object changed since inventory: {name}')
        (output / name).write_bytes(data)
        return item | {'file': name, 'sha256': hashlib.sha256(data).hexdigest()}

    output.mkdir()
    with ThreadPoolExecutor(max_workers=8) as workers:
        items = list(workers.map(save, selected(manifest, burst=burst)))
    (output / 'receipt.json').write_text(json.dumps(items, indent=2) + '\n')
    print(json.dumps({'scans': len(items), 'bytes': sum(item['size_bytes'] for item in items)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--download', type=Path)
    parser.add_argument('--burst', action='store_true', help='Download the window with the densest 5-second burst')
    args = parser.parse_args()
    if args.download is None:
        data = inventory()
        with args.manifest.open('x') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
        print(json.dumps({key: data[key] for key in (
            'listed_date_objects', 'included_scan_objects', 'selected_window_index', 'scan_count_by_window',
        )} | {'stations': len(data['stations']), 'excluded': len(data['excluded_timestamp_objects'])}))
    else:
        data = json.loads(args.manifest.read_text())
        if data['scope'] != 'development' or data['endpoint'] != ENDPOINT:
            raise ValueError('Expected the declared development inventory')
        gather(data, args.download, burst=args.burst)


if __name__ == '__main__':
    main()
