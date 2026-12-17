# Axis Two-Way Audio for Windows

A small Python desktop client for full-duplex audio with an Axis network camera using VAPIX. It streams camera microphone audio to the selected Windows speakers and sends the selected Windows microphone to the camera speaker.

## Requirements

- Windows 10 or later
- Python 3.10+
- An Axis camera with audio input and output enabled, and a user account allowed to access them

## Install and run

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

Enter the camera hostname or HTTP(S) URL, username, and password. Choose the computer's microphone and speakers, then select **Start two-way audio**. Credentials are used in memory for the session and are not saved.

Use HTTPS when it is enabled on the camera. With HTTP, camera credentials and audio are not encrypted in transit.

## Audio processing options

Both controls are optional and can be enabled independently. They process microphone audio before it is sent to the camera:

- **Echo cancellation** uses an adaptive filter with an adjustable 0–250 ms playback-reference delay. Tune the delay if speaker audio is still audible in the microphone signal. The built-in canceller is a lightweight adaptive implementation and may not remove all room echo.
- **Noise suppression** is an adaptive noise gate. It reduces quieter background sound; it is not a studio-grade or neural noise remover.

## VAPIX and compatibility

The client uses `/axis-cgi/audio/receive.cgi` for camera-to-computer audio and `/axis-cgi/audio/transmit.cgi` for computer-to-camera audio, authenticated with HTTP Digest. It requests G.711 µ-law at 8 kHz in multipart form for receive and sends `audio/basic` G.711 µ-law for transmit.

The camera must support the VAPIX Audio API, have audio enabled for the relevant input/output, and permit simultaneous receive/transmit for full duplex. Some cameras or configurations only allow half-duplex or simplex audio. If connection fails, verify the camera's audio settings and that the account has the needed privileges.

## Tests

```powershell
python -m unittest
```