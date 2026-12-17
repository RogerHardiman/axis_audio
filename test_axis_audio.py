import io
import unittest

import numpy as np
import requests

from axis_audio import (
    AudioProcessor,
    decode_mulaw,
    encode_mulaw,
    iter_multipart_audio,
    normalize_camera_url,
)


class MulawTests(unittest.TestCase):
    def test_round_trip_has_expected_quantization(self):
        samples = np.array([-30000, -10000, -1000, 0, 1000, 10000, 30000], dtype=np.int16)
        decoded = decode_mulaw(encode_mulaw(samples))
        self.assertEqual(int(decoded[3]), 0)
        self.assertTrue(np.all(np.sign(decoded) == np.sign(samples)))
        self.assertTrue(np.all(np.abs(decoded.astype(np.int32) - samples) < 1500))

    def test_zero_encodes_as_mulaw_silence(self):
        self.assertEqual(encode_mulaw(np.array([0], dtype=np.int16)), b"\xff")


class AxisStreamTests(unittest.TestCase):
    def test_reads_multipart_audio_payloads(self):
        response = requests.Response()
        response.headers["Content-Type"] = "multipart/x-mixed-replace; boundary=audio"
        response.raw = io.BytesIO(
            b"--audio\r\nContent-Type: audio/basic\r\nContent-Length: 3\r\n\r\n"
            b"\xff\x80\x7f\r\n--audio--\r\n"
        )
        self.assertEqual(list(iter_multipart_audio(response)), [b"\xff\x80\x7f"])

    def test_camera_url_accepts_hostname_and_rejects_embedded_credentials(self):
        self.assertEqual(normalize_camera_url("camera.local"), "http://camera.local")
        self.assertEqual(normalize_camera_url("https://camera.local/"), "https://camera.local")
        with self.assertRaises(ValueError):
            normalize_camera_url("http://user:pass@camera.local")

    def test_disabled_processing_preserves_samples(self):
        samples = np.array([0, 100, -100, 1000, -1000], dtype=np.int16)
        processed = AudioProcessor(False, False, 80).process(samples, np.zeros_like(samples))
        np.testing.assert_array_equal(processed, samples)


if __name__ == "__main__":
    unittest.main()
