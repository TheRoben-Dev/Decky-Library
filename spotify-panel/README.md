# Spotify Panel

Spotify in Quick Access, the way the PS5 does it. Your handheld becomes a Spotify Connect speaker
that keeps playing while you game, and the Quick Access panel shows what's playing and controls it.
Unofficial, and it needs Spotify Premium (Connect playback is Premium-only).

Drawn in the Nightgrid **Dossier** language: ink and paper, 1px hairlines with crosshair corners,
no glow, mono data, a serif track title, and Signal red only for the on-air dot and a liked track.
It reads the `--ng-*` skin contract, so the Dossier theme (or any other) skins it like every other plugin.

## What's in the panel

- **Now playing**: cover, title, artist, album, progress, shuffle, previous, play/pause, next,
  repeat (off, all, one), add to or remove from Liked Songs, and a volume slider for Spotify alone.
- **Standing by**: when music plays on your phone or PC instead, it shows that, with **Play it here**
  to move playback to the handheld.
- **Playlists** (with Liked Songs first), **Albums** and **Artists** from your library. Press A to
  play. *Shuffle when starting* starts on a random track.
- **Devices**: every Spotify Connect device on your account. Pick one to move playback there.
- **Settings**: receiver on/off, start with Game Mode, track pop-ups while Quick Access is closed,
  pause before sleep, even out loudness, audio quality (96/160/320 kbps, default 320), speaker name,
  sign out.

## Sign in

Open the panel and press **Sign in with phone**. Scan the QR code (or open spotify.com/pair and type
the code) and approve. That's it: the handheld is then linked to your account and shows up as a
speaker in Spotify on all your devices, even away from home Wi-Fi. Nothing is typed on the
handheld, and no port has to be opened in the firewall.

## How it works

- `bin/go-librespot` is [go-librespot](https://github.com/devgianlu/go-librespot) 0.10.7, an
  open-source Spotify Connect receiver, shipped unmodified (GPL-3.0, see THIRD_PARTY.md). The
  backend copies it to `~/homebrew/data/Spotify Panel/bin` (Decky's plugin folder is read-only)
  and runs it as your user, never as root.
- It plays through PipeWire's pulse socket (`/run/user/<uid>/pulse/native`), so Steam's volume and
  output device apply as usual.
- Its API listens on `127.0.0.1` only. The backend follows its event stream over a WebSocket, so
  nothing polls; the panel updates the moment a track changes, even when you change it on your phone.
- Library lists come from Spotify's own client services through go-librespot, not the rate-limited
  public Web API, so no Spotify developer app or client ID is needed.

Resources: about 25 MB of memory while the receiver runs, near-zero CPU when idle, and a few
percent of one core while decoding. Signed out, nothing runs. Turn the receiver off in Settings to
free it entirely.

## Files

- Settings: `~/homebrew/settings/Spotify Panel/prefs.json`
- Credentials: `~/homebrew/settings/Spotify Panel/librespot/state.json` (0700 folder; sign out clears them)
- Logs: `~/homebrew/logs/Spotify Panel/librespot.log` (rotated at 512 KB)

## Troubleshooting

- **No sound**: check `librespot.log` for `pulse` errors. The receiver needs the user's PipeWire
  session (`/run/user/1000/pulse/native`); Game Mode always has one.
- **"Spotify Premium required"** in the log: Connect playback won't work on a free account.
- **Speaker missing in the Spotify app**: open the panel; if it says *Receiver off*, press Start.
  Otherwise give Spotify a few seconds after waking from sleep.

## Build

```
pnpm install --frozen-lockfile && pnpm build && ./package.sh   # out/Spotify-Panel.zip
python3 -m unittest discover -s tests -v                       # backend tests (fake receiver)
```

Spotify is a trademark of Spotify AB. This plugin is not made, endorsed or supported by Spotify.
