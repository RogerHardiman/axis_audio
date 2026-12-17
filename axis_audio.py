from __future__ import annotations

import queue
import re
import threading
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import numpy as np
import requests
from requests.auth import HTTPDigestAuth


SAMPLE_RATE = 8000
FRAME_SAMPLES = 160
_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635


class _UplinkBody:
    def __init__(self, audio: TwoWayAudio):
        self.audio = audio

    def __iter__(self) -> Iterator[bytes]:
        return self.audio._uplink_packets()

    def __len__(self) -> int:
        return 9_999_999


def normalize_camera_url(value: str) -> str:
    value = value.strip()
    if "://" not in value:
        value = f"http://{value}"
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Enter a camera hostname or an http(s) URL.")
    if parsed.username or parsed.password:
        raise ValueError("Enter credentials in the username and password fields.")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Enter only the camera address, without a path or query.")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def encode_mulaw(samples: np.ndarray) -> bytes:
    pcm = np.asarray(samples, dtype=np.int16).astype(np.int32)
    sign = np.where(pcm < 0, 0x80, 0)
    magnitude = np.minimum(np.abs(pcm), _ULAW_CLIP) + _ULAW_BIAS
    exponent = np.zeros_like(magnitude)
    for bit in range(1, 8):
        exponent = np.where(magnitude >= (1 << (bit + 7)), bit, exponent)
    mantissa = (magnitude >> (exponent + 3)) & 0x0F
    encoded = ~(sign | (exponent << 4) | mantissa) & 0xFF
    return encoded.astype(np.uint8).tobytes()


def decode_mulaw(payload: bytes) -> np.ndarray:
    encoded = np.frombuffer(payload, dtype=np.uint8).astype(np.int32)
    value = (~encoded) & 0xFF
    sign = value & 0x80
    exponent = (value >> 4) & 0x07
    mantissa = value & 0x0F
    pcm = ((mantissa << 3) + _ULAW_BIAS) << exponent
    pcm -= _ULAW_BIAS
    pcm = np.where(sign != 0, -pcm, pcm)
    return pcm.astype(np.int16)


def iter_multipart_audio(response: requests.Response) -> Iterator[bytes]:
    content_type = response.headers.get("Content-Type", "")
    match = re.search(r'boundary="?([^";]+)"?', content_type, re.IGNORECASE)
    if not match:
        raise RuntimeError(f"Unexpected audio stream content type: {content_type or 'missing'}")
    boundary = b"--" + match.group(1).encode("ascii")
    stream = response.raw

    while True:
        line = stream.readline()
        while line in (b"\r\n", b"\n"):
            line = stream.readline()
        if not line:
            return
        if line.strip() == boundary + b"--":
            return
        if line.strip() != boundary:
            raise RuntimeError("Invalid multipart audio boundary from camera.")

        headers: dict[str, str] = {}
        while True:
            line = stream.readline()
            if not line:
                raise RuntimeError("Camera closed the audio stream mid-header.")
            if line in (b"\r\n", b"\n"):
                break
            name, separator, value = line.decode("latin-1").partition(":")
            if separator:
                headers[name.strip().lower()] = value.strip()

        try:
            length = int(headers["content-length"])
        except (KeyError, ValueError) as error:
            raise RuntimeError("Audio packet is missing a valid Content-Length.") from error
        if length < 1 or length > SAMPLE_RATE * 4:
            raise RuntimeError(f"Unexpected audio packet size: {length} bytes.")
        payload = stream.read(length)
        if len(payload) != length:
            raise RuntimeError("Camera closed the audio stream mid-packet.")
        yield payload


class AudioProcessor:
    def __init__(self, echo_cancel: bool, noise_suppression: bool, echo_delay_ms: int):
        self.echo_cancel = echo_cancel
        self.noise_suppression = noise_suppression
        self.echo_delay = max(0, min(250, echo_delay_ms)) * SAMPLE_RATE // 1000
        self._reference = np.zeros(SAMPLE_RATE * 2, dtype=np.float32)
        self._reference_pos = 0
        self._filter = np.zeros(256, dtype=np.float32)
        self._history = np.zeros(256, dtype=np.float32)
        self._noise_floor = 0.003
        self._noise_gain = 1.0

    def process(self, microphone: np.ndarray, speaker: np.ndarray) -> np.ndarray:
        mic = microphone.reshape(-1).astype(np.float32) / 32768.0
        playback = speaker.reshape(-1).astype(np.float32) / 32768.0
        count = len(mic)
        if count == 0:
            return microphone.copy()
        if not self.echo_cancel and not self.noise_suppression:
            return microphone.copy()

        positions = (self._reference_pos + np.arange(count)) % len(self._reference)
        self._reference[positions] = playback
        ref_positions = (positions - self.echo_delay) % len(self._reference)
        reference = self._reference[ref_positions]
        self._reference_pos = (self._reference_pos + count) % len(self._reference)

        if self.echo_cancel:
            cleaned = np.empty_like(mic)
            for index, (sample, reference_sample) in enumerate(zip(mic, reference)):
                self._history[1:] = self._history[:-1]
                self._history[0] = reference_sample
                estimate = float(np.dot(self._filter, self._history))
                error = sample - estimate
                energy = float(np.dot(self._history, self._history)) + 1e-5
                if energy > 1e-4:
                    self._filter += (0.15 * error / energy) * self._history
                cleaned[index] = error
            mic = cleaned

        if self.noise_suppression:
            level = float(np.sqrt(np.mean(mic * mic)))
            if level < self._noise_floor * 2.5:
                self._noise_floor = 0.98 * self._noise_floor + 0.02 * level
            threshold = max(0.008, self._noise_floor * 3.0)
            target_gain = min(1.0, level / threshold)
            self._noise_gain = 0.75 * self._noise_gain + 0.25 * target_gain
            mic *= self._noise_gain

        return np.clip(mic * 32767.0, -32768, 32767).astype(np.int16)


class TwoWayAudio:
    def __init__(
        self,
        camera_url: str,
        username: str,
        password: str,
        input_device: int | None,
        output_device: int | None,
        echo_cancel: bool,
        noise_suppression: bool,
        echo_delay_ms: int,
        on_status,
    ):
        self.camera_url = camera_url
        self.username = username
        self.password = password
        self.input_device = input_device
        self.output_device = output_device
        self.on_status = on_status
        self.processor = AudioProcessor(echo_cancel, noise_suppression, echo_delay_ms)
        self._stop = threading.Event()
        self._uplink: queue.Queue[np.ndarray] = queue.Queue(maxsize=40)
        self._downlink: queue.Queue[np.ndarray] = queue.Queue(maxsize=24)
        self._responses: list[requests.Response] = []
        self._response_lock = threading.Lock()
        self._pending_output = np.empty(0, dtype=np.int16)
        self._stream = None
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        import sounddevice as sd

        self._stream = sd.Stream(
            samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES,
            channels=(1, 1),
            dtype="int16",
            device=(self.input_device, self.output_device),
            callback=self._audio_callback,
        )
        self._stream.start()
        self._threads = [
            threading.Thread(target=self._receive_audio, name="axis-audio-receive", daemon=True),
            threading.Thread(target=self._transmit_audio, name="axis-audio-transmit", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._response_lock:
            for response in self._responses:
                response.close()
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def _audio_callback(self, indata, outdata, frames, _time_info, status) -> None:
        if status:
            self.on_status(f"Audio device: {status}")
        output = np.zeros(frames, dtype=np.int16)
        filled = 0
        while filled < frames:
            if len(self._pending_output) == 0:
                try:
                    self._pending_output = self._downlink.get_nowait()
                except queue.Empty:
                    break
            count = min(frames - filled, len(self._pending_output))
            output[filled : filled + count] = self._pending_output[:count]
            self._pending_output = self._pending_output[count:]
            filled += count

        outdata[:, 0] = output
        processed = self.processor.process(indata[:, 0], output)
        try:
            self._uplink.put_nowait(processed)
        except queue.Full:
            pass

    def _new_session(self) -> requests.Session:
        session = requests.Session()
        session.auth = HTTPDigestAuth(self.username, self.password)
        return session

    def _register_response(self, response: requests.Response) -> None:
        with self._response_lock:
            self._responses.append(response)

    def _receive_audio(self) -> None:
        session = self._new_session()
        url = f"{self.camera_url}/axis-cgi/audio/receive.cgi"
        try:
            response = session.get(
                url,
                params={
                    "audio": "1",
                    "audiocodec": "g711",
                    "audiosamplerate": str(SAMPLE_RATE),
                    "httptype": "multipart",
                },
                stream=True,
                timeout=(5, 1),
            )
            self._register_response(response)
            response.raise_for_status()
            self.on_status("Camera microphone connected.")
            for packet in iter_multipart_audio(response):
                if self._stop.is_set():
                    break
                samples = decode_mulaw(packet)
                try:
                    self._downlink.put_nowait(samples)
                except queue.Full:
                    try:
                        self._downlink.get_nowait()
                    except queue.Empty:
                        pass
                    self._downlink.put_nowait(samples)
        except (requests.RequestException, RuntimeError) as error:
            if not self._stop.is_set():
                self.on_status(f"Camera audio receive failed: {error}")
        finally:
            session.close()

    def _uplink_packets(self) -> Iterator[bytes]:
        while not self._stop.is_set():
            try:
                samples = self._uplink.get(timeout=0.2)
            except queue.Empty:
                continue
            yield encode_mulaw(samples)

    def _transmit_audio(self) -> None:
        session = self._new_session()
        endpoint = f"{self.camera_url}/axis-cgi/audio/transmit.cgi"
        probe = None
        try:
            # Prime Digest authentication before opening the non-rewindable audio body.
            probe = session.get(
                f"{self.camera_url}/axis-cgi/param.cgi",
                params={"action": "list", "group": "Properties.Audio"},
                timeout=(5, 5),
            )
            self._register_response(probe)
            probe.raise_for_status()
            probe.close()
            self.on_status("Camera speaker connected.")
            response = session.post(
                endpoint,
                data=_UplinkBody(self),
                headers={
                    "Content-Type": "audio/basic",
                    "Connection": "Keep-Alive",
                    "Cache-Control": "no-cache",
                },
                timeout=(5, None),
            )
            self._register_response(response)
            response.raise_for_status()
        except (requests.RequestException, RuntimeError) as error:
            if not self._stop.is_set():
                self.on_status(f"Camera audio transmit failed: {error}")
        finally:
            if probe is not None:
                probe.close()
            session.close()
