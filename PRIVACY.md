# Privacy

Codetta is private by design. It runs on your own server, and your music, your
tags and what you do with them stay there.

## What Codetta never does

- **No tracking, no analytics, no telemetry.** Codetta doesn't count users,
  report crashes, collect usage statistics or "phone home". There is no code
  for it.
- **No ads, no accounts with us.** There is no Codetta company server to sign
  in to. The only account is the one on your own server.
- **Nothing from other sites in the page.** The web page loads only from your
  server: its fonts and icons are built in, and cover art fetched from the
  internet is passed through your server first. A strict Content Security
  Policy makes the browser refuse anything else.
- **No logs of what you do.** The Docker image runs without an access log.
  Sign-in sessions store the user name and when they expire, nothing about
  your device or address. Failed sign-ins are counted per address in memory
  only (to slow down password guessing) and forgotten on restart.

## Offline unless you opt in

Out of the box Codetta never connects to the internet. Online features are
*connections*, each off until you turn it on (in the first setup steps or in
**Settings**), each saying exactly what it sends:

| Connection | Sends | To |
|---|---|---|
| MusicBrainz | the album and artist names you search for, and the release IDs you pick. The features you switch on ask by themselves too: the Inbox and Auto-match for the albums they work on, Library health for updates to matched albums, and artist pages for an artist's albums | musicbrainz.org, coverartarchive.org |
| Deezer | the album and artist names you search for, the IDs of albums you pick, the names of artists whose pictures Codetta shows, and the artist playing when Autoplay needs more songs | api.deezer.com, its image server |
| iTunes | the album and artist names you search for, and the IDs of albums you pick | itunes.apple.com, is1-ssl.mzstatic.com |
| Bandcamp | the album and artist names you search for, the Bandcamp album links or IDs you pick, and requests for those albums' public pages and cover images | bandcamp.com, f4.bcbits.com |
| Discogs | the album and artist names you search for, the IDs of releases you pick, and your Discogs token (in a header, to Discogs only) | api.discogs.com, i.discogs.com |
| AcoustID | a fingerprint of each track's sound (a short code, never the audio) and its length, when you press Listen or the Inbox identifies a song by sound, with your AcoustID account's key if you connected one | api.acoustid.org |
| LRCLIB lyrics | a track's artist, title, album and length, when you press Find lyrics (for one song, an album or the whole library) or open the lyrics of a playing song that has none | lrclib.net |
| Apple Music animated covers | the album and artist names of albums in your library, and requests for each album's page and video | itunes.apple.com, music.apple.com, mvod.itunes.apple.com |
| Popular songs | the MusicBrainz recording IDs of the songs on an album you open in Home, or of an artist whose page you open (to Deezer: the album and artist names instead) | api.listenbrainz.org, api.deezer.com |
| Wikipedia bios | the Wikidata ID of the artist, album or genre you open | wikidata.org, wikipedia.org |
| ListenBrainz | the MusicBrainz IDs of the artists playing, when Autoplay needs more songs; with your token, what you play | listenbrainz.org |
| Last.fm | what you play (title, artist, album and when), once you've connected your account | ws.audioscrobbler.com |
| AudioMuse-AI | the title and artist of the song playing, when Autoplay needs more songs | your AudioMuse-AI server |
| Playlist links | the ID of a playlist you paste, only when you import it (its public page: no sign-in) | api.deezer.com, open.spotify.com or music.apple.com |
| Soulseek (slskd) | your searches, to your own slskd (which asks other Soulseek users) | your slskd server |
| Lidarr | which folders changed; Codetta also reads Lidarr's folders and settings | your Lidarr server |
| Music server | only a request to scan, when files change. If you link your account under Favourites in sync, also your favourites and searches for those songs | your Navidrome, Jellyfin, Emby, Plex or Lyrion |
| Phone notifications | the title and text of each notification you chose to send (like an album name waiting in the inbox), and your token if the service needs one | ntfy.sh or your own ntfy, your Gotify server, or the webhook address you set |
| Update check | nothing about you: it asks GitHub for the latest version, twice a day | api.github.com |

`CODETTA_OFFLINE=on` blocks every connection, whatever else is set. Each
request names Codetta and its version as the user agent (MusicBrainz asks
apps to do this); nothing identifies you.

## Your data

Everything Codetta keeps lives in your config folder: your account (with a
scrypt-hashed password) and those of the people you add, sessions, Activity,
Tag Presets, the search index, and the settings you choose. Your favourites,
ratings, playlists and what you've played (which Stats and mixes are made from)
are there too, separate for each person and never shown to the others, unless
someone shares a playlist or their album ratings. Delete the folder and it's
gone.

## Security

See [SECURITY.md](SECURITY.md) for how Codetta protects your library: signed-in
access only, cross-site protection, size limits, safe writes and how to report
a problem.
