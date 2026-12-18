from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase
from PIL import Image


class ProbeTests(SimpleTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.photo = self.root / "test.jpg"
        Image.new("RGB", (16, 9)).save(self.photo)
        client = patch("surfer.api_utils.SamsungTVWS")
        self.tv = client.start().return_value
        self.addCleanup(client.stop)
        self.tv.rest_device_info.return_value = {"device": {"PowerState": "on"}}
        self.art = self.tv.art.return_value
        self.art.get_artmode.return_value = "on"
        self.art.upload.return_value = "MY_A"
        self.art.get_current.return_value = {"content_id": "MY_A"}
        self.output = StringIO()

    def probe(self, **kwargs):
        call_command("probe_tv", "192.168.1.10", token_dir=str(self.root),
                     stdout=self.output, **kwargs)

    def test_inspect(self):
        self.probe()
        self.art.upload.assert_not_called()
        self.art.select_image.assert_not_called()
        self.art.close.assert_called_once()

    def test_watching(self):
        self.art.get_artmode.return_value = "off"
        with self.assertRaises(CommandError):
            self.probe(display=str(self.photo))
        self.art.upload.assert_not_called()
        self.art.set_artmode.assert_not_called()

    def test_off(self):
        self.tv.rest_device_info.return_value = {"device": {"PowerState": "off"}}
        with self.assertRaises(CommandError):
            self.probe(display=str(self.photo))
        self.tv.art.assert_not_called()

    def test_mode_change(self):
        self.art.get_artmode.side_effect = ["on", "on", "off"]
        with self.assertRaisesMessage(CommandError, "Uploaded but not selected"):
            self.probe(display=str(self.photo))
        self.art.select_image.assert_not_called()

    @patch("surfer.management.commands.probe_tv.time.sleep")
    def test_confirm(self, sleep):
        self.probe(display=str(self.photo), matte="none")
        self.art.upload.assert_called_once_with(self.photo.read_bytes(),
                                                file_type="JPEG", matte="none")
        self.art.select_image.assert_called_once_with("MY_A")
        self.assertEqual(self.tv.art.call_count, 3)
        self.assertIn("Selection confirmed", self.output.getvalue())

    @patch("surfer.management.commands.probe_tv.time.sleep")
    def test_mismatch(self, sleep):
        self.art.get_current.return_value = {"content_id": "MY_B"}
        with self.assertRaisesMessage(CommandError, "unconfirmed"):
            self.probe(display=str(self.photo))
        self.art.upload.assert_called_once()

    def test_invalid_file(self):
        self.photo.write_bytes(b"invalid")
        with self.assertRaisesMessage(CommandError, "JPEG validation"):
            self.probe(display=str(self.photo))
        self.tv.rest_device_info.assert_not_called()

    def test_unreachable(self):
        self.tv.rest_device_info.side_effect = TimeoutError("private details")
        with self.assertRaises(CommandError) as error:
            self.probe()
        self.assertNotIn("private details", str(error.exception))
        self.tv.art.assert_not_called()
