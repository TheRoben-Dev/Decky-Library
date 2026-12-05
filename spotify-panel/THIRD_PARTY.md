# Third-party software

## Spotify Soloist (not included)

Spotify's headless player. It is not part of this plugin and must not be redistributed: the plugin
downloads it from Spotify (https://soloist-builds.spotifycdn.com) on the user's request and runs it
with the user's own API key, under Spotify's terms. See
https://developer.spotify.com/documentation/soloist/reference/downloads-and-updates

## go-librespot 0.10.7 (bin/go-librespot)

Open-source Spotify Connect client by devgianlu and contributors, licensed under the GNU General
Public License v3.0 (full text in `bin/LICENSE.go-librespot`).

The binary is the unmodified upstream release `go-librespot_linux_x86_64.tar.gz`
(SHA-256 `0712061edc269e935492c109c215c83d2998a240775789cb77d2a803f05fd816`), checked by
`package.sh` when the zip is built. It runs as a separate program; the plugin only talks to its
local HTTP API. Source for this exact version:
https://github.com/devgianlu/go-librespot/tree/v0.10.7

## qrcode-generator (bundled in dist/index.js)

By Kazuhiko Arase, MIT license. https://github.com/kazuhikoarase/qrcode-generator

## react-icons (bundled in dist/index.js)

MIT license (Font Awesome icons: CC BY 4.0). https://github.com/react-icons/react-icons

Spotify is a trademark of Spotify AB. This plugin is not made, endorsed or supported by Spotify.
