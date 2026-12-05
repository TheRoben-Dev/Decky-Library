"""Plugin preferences and the go-librespot config.yml written from them."""
import json
import os
import socket

DEFAULTS = {
    "autostart": True,       # start the receiver when Decky loads (only once signed in)
    "deviceName": "",        # "" = detected from the hardware
    "bitrate": 320,          # 96 / 160 / 320 kbps
    "normalise": True,       # Spotify's loudness normalisation
    "toasts": True,          # pop-up on track change while Quick Access is closed
    "pauseOnSleep": True,    # pause before the device suspends
    "colourArt": False,      # Dossier shows cover art in mono unless this is on
}
BITRATES = (96, 160, 320)


def detect_name() -> str:
    """'ROG Ally', 'Steam Deck', 'Legion Go'... or the hostname."""
    product = ""
    for f in ("/sys/class/dmi/id/product_name", "/sys/class/dmi/id/board_name"):
        try:
            with open(f) as fh:
                product += " " + fh.read().strip()
        except OSError:
            pass
    p = product.lower()
    for key, name in (("rog ally x", "ROG Ally X"), ("rog ally", "ROG Ally"), ("rc71l", "ROG Ally"),
                      ("rc72l", "ROG Ally X"), ("jupiter", "Steam Deck"), ("galileo", "Steam Deck"),
                      ("legion go s", "Legion Go S"), ("legion go", "Legion Go"), ("83e1", "Legion Go"),
                      ("claw", "MSI Claw")):
        if key in p:
            return name
    return socket.gethostname() or "Game Mode"


def clean_prefs(raw: dict) -> dict:
    p = dict(DEFAULTS)
    for k, v in (raw or {}).items():
        if k not in DEFAULTS:
            continue
        if k == "bitrate":
            v = int(v) if int(v) in BITRATES else DEFAULTS["bitrate"]
        elif k == "deviceName":
            v = " ".join(str(v).split())[:40]
        else:
            v = bool(v)
        p[k] = v
    return p


def load_prefs(path: str) -> dict:
    try:
        with open(path) as f:
            return clean_prefs(json.load(f))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_prefs(path: str, prefs: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(prefs, f, indent=1)
    os.replace(tmp, path)


def yaml_str(s: str) -> str:
    # A JSON string is a valid YAML double-quoted scalar.
    return json.dumps(s)


def render(prefs: dict, port: int, pulse_socket: str) -> str:
    """config.yml for one daemon run. Credentials come from state.json once signed in;
    until then device_auth shows a spotify.com/pair code over the API."""
    name = prefs["deviceName"] or detect_name()
    lines = [
        "# Written by Spotify Panel on every start; edits here are overwritten.",
        "log_level: info",
        "log_disable_timestamp: false",
        f"device_name: {yaml_str(name)}",
        "device_type: game_console",
        "audio_backend: pulseaudio",
        f"audio_backend_runtime_socket: {yaml_str(pulse_socket)}",
        f"bitrate: {int(prefs['bitrate'])}",
        "volume_steps: 100",
        "initial_volume: 60",
        f"normalisation_disabled: {'false' if prefs['normalise'] else 'true'}",
        "external_volume: false",
        "mpris_enabled: false",
        "zeroconf_enabled: false",
        "credentials:",
        "  type: device_auth",
        "cache:",
        "  enabled: false",
        "metadata:",
        "  enabled: false",
        "server:",
        "  enabled: true",
        "  address: 127.0.0.1",
        f"  port: {int(port)}",
        "  image_size: default",
    ]
    return "\n".join(lines) + "\n"
