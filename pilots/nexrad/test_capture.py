from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from capture import Capture, Listing, SCHEMA, download, list_volumes, prefixes_at, stamp


PREFIX = "2026/11/30/KTLX/"
FIRST = PREFIX + "KTLX20261130_120000_V06"
SECOND = PREFIX + "KTLX20261130_120600_V06"


def listing(*keys, etag='"first"'):
    return Listing(PREFIX, stamp(), stamp(), 1, [
        (key, etag, 20, "2026-11-30T12:00:00+00:00", None, stamp()) for key in keys
    ])


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "spool").mkdir()
        self.capture = Capture(self.root, ("KTLX",), 60)
        self.db = self.capture.connect()
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.cutoff = (datetime.now(UTC) + timedelta(hours=1)).isoformat(timespec="microseconds")

    def save(self, data, *, initial=False):
        with self.db:
            self.capture.save_listing(self.db, data, initial=initial, cutoff=self.cutoff)

    def rows(self):
        return self.db.execute("SELECT * FROM volumes ORDER BY id").fetchall()

    def test_repeated_listing_records_one_live_row_and_bracket(self):
        first_listing = listing(FIRST)
        self.save(first_listing, initial=True)
        live_listing = listing(FIRST, SECOND)
        self.save(live_listing)
        self.save(listing(FIRST, SECOND))
        inventory, live = self.rows()
        self.assertEqual(inventory["state"], "inventory")
        self.assertEqual(live["state"], "pending")
        self.assertEqual(live["station"], "KTLX")
        self.assertEqual(live["previous_check_ended_utc"], first_listing.ended)
        self.assertEqual(live["first_seen_utc"], live_listing.volumes[-1][-1])

    def test_replaced_object_is_a_revision(self):
        self.save(listing(), initial=True)
        self.save(listing(FIRST))
        self.save(listing(FIRST, etag='"replacement"'))
        live, revision = self.rows()
        self.assertEqual(live["state"], "pending")
        self.assertEqual(revision["role"], "revision")
        self.assertEqual(revision["state"], "inventory")

    def test_retry_then_ready_and_duplicate_content(self):
        self.save(listing(), initial=True)
        self.save(listing(FIRST, SECOND))
        part = self.root / "spool/example"
        part.write_bytes(b"archive")
        digest = "d" * 64
        duplicate_path = self.root / "spool/duplicate"
        duplicate_path.write_bytes(b"archive")
        with patch("capture.download", side_effect=[OSError("temporary"), (part, digest), (duplicate_path, digest)]):
            self.capture.receive(self.db, self.rows()[0], self.cutoff)
            failed = self.rows()[0]
            self.assertEqual(failed["state"], "pending")
            self.assertEqual(failed["attempts"], 1)
            self.assertIsNotNone(failed["retry_utc"])
            self.assertIsNone(failed["ready_utc"])
            self.capture.receive(self.db, failed, self.cutoff)
            self.capture.receive(self.db, self.rows()[1], self.cutoff)
        good, duplicate = self.rows()
        self.assertEqual((good["state"], good["attempts"]), ("ready", 2))
        self.assertEqual((duplicate["state"], duplicate["ready_utc"]), ("duplicate", None))
        self.assertTrue(part.is_file())
        self.assertFalse(duplicate_path.exists())
        n_ready = self.db.execute("SELECT count(*) FROM events WHERE kind='ready'").fetchone()[0]
        self.assertEqual(n_ready, 1)

    def test_download_cleans_up_partial_object(self):
        self.save(listing(), initial=True)
        self.save(listing(FIRST))
        with patch("capture.urlopen", return_value=BytesIO(b"AR2V partial")):
            with self.assertRaisesRegex(ValueError, "listed bytes"):
                download(self.rows()[0], self.root / "spool")
        self.assertEqual(list((self.root / "spool").iterdir()), [])

    def test_near_midnight_checks_both_days_for_every_station(self):
        stations = ("KTLX", "KINX")
        before = prefixes_at(datetime(2026, 11, 30, 23, 59, tzinfo=UTC), stations)
        after = prefixes_at(datetime(2026, 12, 1, 0, 1, tzinfo=UTC), stations)
        for station in stations:
            for day in ("2026/11/30", "2026/12/01"):
                prefix = f"{day}/{station}/"
                self.assertIn(prefix, before)
                self.assertIn(prefix, after)

    def test_source_paginates_and_filters_station_and_metadata(self):
        def page(truncated, keys, token=""):
            objects = "".join(f"<Contents><Key>{k}</Key><ETag>abc</ETag><Size>42</Size></Contents>"
                              for k in keys)
            return BytesIO(f"""<ListBucketResult><Prefix>{PREFIX}</Prefix>
                 <IsTruncated>{truncated}</IsTruncated>
                 <NextContinuationToken>{token}</NextContinuationToken>{objects}
                 </ListBucketResult>""".encode())

        with patch("capture.urlopen", side_effect=[
            page("true", [FIRST, FIRST + "_MDM", FIRST.replace("KTLX2026", "KINX2026")], "next"),
            page("false", [SECOND]),
        ]) as opener:
            result = list_volumes(PREFIX)
        self.assertEqual(result.pages, 2)
        self.assertEqual([row[0] for row in result.volumes], [FIRST, SECOND])
        query = parse_qs(urlsplit(opener.call_args.args[0].full_url).query)
        self.assertEqual(query["continuation-token"], ["next"])


if __name__ == "__main__":
    unittest.main()
