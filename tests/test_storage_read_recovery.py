import unittest
from unittest.mock import patch,MagicMock
from urllib.error import HTTPError,URLError
from io import BytesIO
from engine.object_storage import Storage

class StorageRecovery(unittest.TestCase):
    def setUp(self):
        self.s=Storage.__new__(Storage)
        self.s.headers={}
    @patch("engine.object_storage.time.sleep")
    @patch("engine.object_storage.urlopen")
    def test_transient_read_then_success(self,open_,sleep):
        ok=MagicMock()
        ok.__enter__.return_value.status=200
        ok.__enter__.return_value.read.return_value=b"[]"
        open_.side_effect=[HTTPError("https://example.com",500,"temporary",{},BytesIO(b"")),URLError("temporary"),ok]
        self.assertEqual(self.s.call("/rest/v1/stocks"),(200,b"[]"))
        self.assertEqual(open_.call_count,3)
    @patch("engine.object_storage.time.sleep")
    @patch("engine.object_storage.urlopen")
    def test_no_unsafe_write_retry(self,open_,sleep):
        open_.side_effect=HTTPError("https://example.com",500,"temporary",{},BytesIO(b""))
        self.assertEqual(self.s.call("/rest/v1/stocks","POST",b"[]")[0],500)
        self.assertEqual(open_.call_count,1)
        sleep.assert_not_called()
