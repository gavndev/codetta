<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/hero-dark.webp">
    <img src="docs/media/hero-light.webp" alt="Codetta: your music library, looked after. And played. A wall of album covers and Codetta's own mixes: Morning Mix, Hip Hop Mix, Night Mix." width="900">
  </picture>
</p>

<p align="center">
  <strong>Your music library, looked after. And played. On your own server.</strong><br>
  Fix tags, match albums on MusicBrainz, organize your files and bring in new music.<br>
  Then listen in your browser or any Subsonic app, with mixes made from how you listen.
</p>

<p align="center">
  <img alt="Status: stable" src="https://img.shields.io/badge/status-stable-2f9e44">
  <img alt="Version 1.0.0" src="https://img.shields.io/badge/version-1.0.0-0e7c74">
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-555"></a>
  <a href="https://github.com/gavndev/codetta/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/gavndev/codetta/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/gavndev/codetta/pkgs/container/codetta"><img alt="Docker image on ghcr.io" src="https://img.shields.io/badge/docker-ghcr.io-2496ed"></a>
  <img alt="Plays in Subsonic apps" src="https://img.shields.io/badge/plays%20in-Subsonic%20apps-e8590c">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#look-after-your-library">Features</a> ·
  <a href="#listen-to-it">Listen</a> ·
  <a href="#how-codetta-compares">Compare</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="#whats-new">What's new</a>
</p>

---

Downloads with no tags. An album where every track spells the artist differently. A folder that shows up
as *Unknown Album*. I made Codetta for home server users like me who want finer control over their
library. It's my hobby project, and I thought it could be useful to others too.

It lives on your server, next to your music. **Open it on your laptop or phone, fix what's wrong, and
press play.** Your files are updated safely, and anything Codetta does can be undone. Use it alongside [Navidrome](https://www.navidrome.org/), Jellyfin or Plex, or on its own.

> [!NOTE]
> **This is Codetta 1.0.** It's careful with your files and used daily on real libraries, but keep a
> backup of your music, as you would with any tool that edits files.

> **Codetta is AI-Assisted.** I understand the controversy surrounding AI usage in software. I prioritize transparency, hence the disclaimer for those who do not favor AI. This project is assisted by Claude Code.

## Quick start

On a server with [Docker](https://docs.docker.com/engine/install/):

```sh
mkdir codetta && cd codetta
curl -fsSLO https://raw.githubusercontent.com/gavndev/codetta/main/docker-compose.yml
cat > docker-compose.override.yml <<'EOF'
services:
  codetta:
    environment:
      PUID: "1000"   # the user that owns your music (ls -ln /path/to/music)
      PGID: "1000"
    volumes:
      - /path/to/your/music:/music
      # Optional: where new music lands (downloads, rips), for the inbox
      # - /path/to/downloads:/inbox
EOF
docker compose up -d
```

Open `http://<your-server>:8111`, create your account and follow a few short setup steps. The
[install guide](docs/install.md) covers everything else, including updates.

**No server?** Download the desktop app (preview) for Windows, Mac or Linux from the
[latest release](https://github.com/gavndev/codetta/releases/latest) and unzip it — no Docker, no sign-in,
with a portable mode for a USB stick. See [Codetta on your computer](docs/desktop.md). Or
`pipx install codetta` or `sudo snap install codetta`, then `codetta`
([on your own computer](docs/install.md#on-your-own-computer)).

Runs on Intel/AMD and ARM, from a Raspberry Pi 4 up, in about 70 MB of memory.

## Look after your library

### Fix tags, one track or a whole album

Change only what you need, or fill in one track and save it to the whole folder, cover art included.
You see every change before it's written. Tag tools do the tedious parts: tags from file names, a pasted
tracklist, garbled text, lyrics and ReplayGain.

<p align="center">
  <img src="docs/media/fix-an-album.webp" alt="Adding a genre and cover art on one track of Vespertine, then saving them to all twelve tracks in the folder" width="900">
</p>

### Match albums on MusicBrainz

Official titles, credits, dates and covers, reviewed file by file. Pick your edition, or match loose
songs by sound. Discogs, Deezer, iTunes and Bandcamp help with what MusicBrainz doesn't have.

<p align="center">
  <img src="docs/media/match.webp" alt="Matching Rumours on MusicBrainz: the releases found, the one picked, then Other editions to switch to a CD edition, with the changes listed per file" width="900">
</p>

### Bring in new music

Point Codetta at your downloads folder. It matches what arrives and files it in the right place, on its
own or after a quick look from you.

<p align="center">
  <img src="docs/media/inbox.webp" alt="The inbox with four downloaded songs: three matched to their albums, one of them already in the library, one not found. Reviewing Hyperballad and writing its tags from Björk's Post" width="900">
</p>

### And keep it tidy

- **Organize** renames and moves files with a pattern like `{albumartist}/{album} ({year})/{disctrack} {title}`, with a preview and undo.
- **Auto-match and Library health** work through what you have: split albums, missing tracks, damaged audio and duplicates.
- **Replace a song's file** with a better copy, and its tags, cover, plays and playlists stay.
- **Search** by any tag (`genre: rap year: 2024`), and beyond your library with `!mb`, `!dg`, `!dz`, `!it` or `!bc`.

## Listen to it

### Mixes that build themselves

Morning Mix, On Repeat, Discovery, Forgotten Gems, your top genres and artists: all made on your server,
from how you listen, each with its own cover. Or make your own from decades, genres, artists and tempo.

<p align="center">
  <img src="docs/media/mixes.webp" alt="The Mixes shelf in Home, with a cover for each mix, then opening the Hip-Hop Mix and pressing Play" width="900">
</p>

### Artists and albums, like a music app

Top songs, bios, similar artists, and the albums you don't have yet. Genres have their own family trees
(Trap under Hip-Hop, Neo Soul under Soul). Every song has a badge for its quality, and you can rate songs
and albums. **Paste a playlist link** from Spotify, Apple Music or Deezer to make it from the songs you have,
or **Shazam a song on your phone** and find it in Codetta ([beta](docs/song-recognition.md)).

<p align="center">
  <img src="docs/media/artist-page.webp" alt="Going from Rumours to Fleetwood Mac's page: their picture and bio, similar artists, top songs, albums, and the albums not in the library yet" width="900">
</p>

### A player of its own

Up next, lyrics that follow the song **word by word**, and animated covers. When the queue runs out,
**Autoplay** carries on with songs that fit. Stop on one device and pick up where you left off on another.

<p align="center">
  <img src="docs/media/player.webp" alt="Playing a song on a desktop: the player bar along the bottom, Up next and the lyrics following the song word by word in the panel on the right, then the big player with its lyrics" width="900">
</p>

### On your phone, and in your music apps

Add Codetta to your Home Screen and it feels like an app. Or play from it in **Symfonium, Feishin, Narjo**
and other Subsonic apps, with your favourites, playlists and mixes. [More →](docs/music-apps.md)

<p align="center">
  <img src="docs/media/phone-listening.webp" alt="Codetta on a phone, opened from the Home Screen: the listening home, the Morning Mix with its cover, then the full-screen player and what's up next" width="320">
</p>

### For everyone at home

Everyone gets their own favourites, plays, mixes and playlists, and can share the ones they like. They can
play everything and change nothing, unless you let them manage the library too. Sign in with single sign-on, send plays to
ListenBrainz or Last.fm, and bring your history over from Navidrome.
[More →](docs/features.md#sharing-with-your-household)

## Built for your server

- **Safe:** every save is checked on a copy before it replaces the original, and you can undo it from Activity.
- **Private:** no tracking, and every online service is off until you turn it on. [Privacy](PRIVACY.md) · [Security](SECURITY.md)
- **Backed up:** one file holds your accounts, favourites, plays, playlists and settings.
- **Fits in:** [media servers](docs/media-servers.md), [Lidarr](docs/lidarr.md), [Alexa](docs/alexa.md), [dashboards](docs/dashboard.md), [the terminal](docs/cli.md), and Soulseek [through slskd](docs/features.md#soulseek-through-slskd).

[**See every feature →**](docs/features.md#every-feature-at-a-glance)

## How Codetta compares

| | **Codetta** | [Picard](https://picard.musicbrainz.org/) | [beets](https://beets.io/) | [Metadata Remote](https://github.com/wow-signal-dev/metadata-remote) |
|---|---|---|---|---|
| What it is | Web app on your server or desktop app | Desktop app | Command line | Web app on your server |
| Use it from your phone | ✅ Designed for it | ❌ | ❌ | ➖ Responsive |
| Match on MusicBrainz | ✅ Reviewed per file | ✅ | ✅ On import | ➖ Suggestions |
| Import a downloads folder | ✅ Inbox | ❌ | ✅ `beet import` | ❌ |
| Undo | ✅ Across restarts | ❌ | ❌ | ✅ Until restart |
| Stream to music apps | ✅ Subsonic apps | ❌ | ➖ MPD, via a plugin | ❌ |
| Mixes from your listening | ✅ | ❌ | ❌ | ❌ |
| License | AGPL-3.0 | GPL-2.0 | MIT | AGPL-3.0 |

[Full comparison →](docs/comparison.md)

## Documentation

**[Install & update](docs/install.md)** · **[On your computer](docs/desktop.md)** · **[Configuration](docs/configuration.md)** · **[Features](docs/features.md)** ·
**[In the terminal](docs/cli.md)** · **[FAQ](docs/faq.md)** · **[Architecture](ARCHITECTURE.md)** · **[Privacy](PRIVACY.md)** · **[Security](SECURITY.md)** ·
**[What's new](CHANGELOG.md)**

## Contributing

Bug reports, ideas and pull requests are all welcome. [Open an issue](https://github.com/gavndev/codetta/issues)
(even a quick "this confused me" helps), or read [CONTRIBUTING.md](CONTRIBUTING.md) before writing code.
Forks are welcome too; please give yours a different name.

## Support

Codetta is free and open source, and it stays that way. If it's saved you some time, there's a tip jar on
[Ko-fi](https://ko-fi.com/gavndev). A star or telling a friend helps just as much.

## License

[GNU AGPL v3.0](LICENSE) or later: use it, study it, change it and share it. If you run a modified version
for others, you must share your changes under the same license.

Copyright (C) 2026 Gavin Griggs and contributors.

## Thanks

To everyone who reported a bug, shaped a feature or sent a fix:

<details>
<summary>People who helped make Codetta better</summary>

- [BernoldM](https://github.com/BernoldM): six suggestions for iTunes matching, all now in Codetta ([#3](https://github.com/gavndev/codetta/issues/3))
- [lalinsky](https://github.com/lalinsky), AcoustID's maintainer: the heads-up about AcoustID's user keys ([#6](https://github.com/gavndev/codetta/issues/6))
- [EddieFAF](https://github.com/EddieFAF): release type, label and catalog number in folder names ([#8](https://github.com/gavndev/codetta/issues/8))
- [ope_poe](https://www.reddit.com/user/ope_poe): the question that brought Lyrion Music Server support
- [Thedevelop3r](https://github.com/Thedevelop3r) (Bilal Amjad): Codetta's first code contribution, safer cover saves ([#9](https://github.com/gavndev/codetta/pull/9))
- [jpjpjunior](https://github.com/jpjpjunior): lighter covers ([#25](https://github.com/gavndev/codetta/pull/25)), and more than one library in the music folder ([#26](https://github.com/gavndev/codetta/issues/26), [#27](https://github.com/gavndev/codetta/pull/27), [#28](https://github.com/gavndev/codetta/pull/28), [#29](https://github.com/gavndev/codetta/pull/29))
- [Music47ell](https://github.com/Music47ell) (Ahmet ALMAZ): saving tags on network and cloud mounts ([#57](https://github.com/gavndev/codetta/pull/57))

</details>

[Open an issue](https://github.com/gavndev/codetta/issues) and you could be next on this list.

Codetta stands on [mutagen](https://github.com/quodlibet/mutagen), [FastAPI](https://fastapi.tiangolo.com/),
the [Schibsted Grotesk](https://github.com/schibsted/schibsted-grotesk) typeface and
[MusicBrainz Picard](https://picard.musicbrainz.org/docs/mappings/)'s tag mappings.

Made by [Gavin Griggs](https://gavingriggs.me).

<a href="https://alternativeto.net/software/codetta/about/?utm_source=badge&utm_medium=referral"><img alt="Codetta | AlternativeTo" src="https://alternativeto.net/static/badges/badge-compact-color.svg"></a>

<sub>The header, screenshots and clips show real releases for illustration: the covers belong to their artists and labels, and the audio files are silent stand-ins.</sub>
