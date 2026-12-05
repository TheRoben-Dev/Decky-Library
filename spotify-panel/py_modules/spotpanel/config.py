"""Plugin preferences and the go-librespot config.yml written from them."""
import json
import os
import socket

DEFAULTS = {
    "autostart": True,       # start the receiver when Decky loads (only once signed in)
    "deviceName": "",        # "" = detected from the hardware
    "toasts": True,          # pop-up on track change while Quick Access is closed
    "pauseOnSleep": True,    # pause before the device suspends
    "colourArt": False,      # Dossier shows cover art in mono unless this is on
}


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
        if k == "deviceName":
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
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(prefs, f, indent=1)
    os.replace(tmp, path)


def yaml_str(s: str) -> str:
    # A JSON string is a valid YAML double-quoted scalar.
    return json.dumps(s)


def render(port: int) -> str:
    """config.yml for the library helper: go-librespot signed in as the user, used only for what
    Soloist can't do (library lists, Liked Songs, the Connect device list). It registers as an
    OBSERVER device, so Spotify doesn't offer it as a speaker, and never opens audio."""
    lines = [
        "# Written by Spotify Panel on every start; edits here are overwritten.",
        "log_level: info",
        'device_name: "Spotify Panel library"',
        "device_type: observer",
        "audio_backend: pipe",
        'audio_output_pipe: "/dev/null"',
        "volume_steps: 100",
        "mpris_enabled: false",
        "zeroconf_enabled: false",
        "disable_autoplay: true",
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
