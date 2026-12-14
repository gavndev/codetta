# Autoplay

When an album or folder you're playing ends, Autoplay keeps the music going with songs
like it, **picked from your own library**. It never downloads or streams anything from
elsewhere: every suggestion is matched to a file you already have, and songs it can't
find in your library are simply skipped.

Turn it on or off with the **∞** button in the full player (tap the now-playing bar to
open it). It's on unless you turn it off, and the choice is remembered per browser. The
songs it adds appear under **Autoplay** in *Up next*, with what they're similar to and
which service picked them. Remove any of them with ×, like any queued song.

## How it picks

Every song that could follow gets a score for how well it fits the one that just played,
and the best fits play. From what counts most to what counts least:

| What | Example |
|---|---|
| **The same people** | The playing artist's other songs, and everyone credited on the track: a song by Brandy featuring Ye leads to Brandy's songs, Ye's songs, and songs either of them guests on |
| **Similar artists** | Artists people listen to together (ListenBrainz) and Deezer's related artists. An artist both name counts for more |
| **The same era** | A song from within a few years fits best. One from more than a decade away is held back, even by the same artist |
| **The same genres** | The more of the playing song's genres a song shares, the better |
| **Your own listening** | Songs you've played around the same time as this one, more than once |
| **How it sounds** | Songs AudioMuse-AI says sound alike get a lift. It never leads by itself: sounding alike isn't the same as belonging together |

Interludes, skits, intros and outros are left for when you play their album.

To keep things varied, a batch never repeats a song you've played in this visit, plays at
most two songs by one artist in ten, never the same artist twice in a row while someone
else fits, and never two songs from the same album in a row. If your library has little
that fits, you get more by the same people rather than something unrelated.

**Good tags make good picks.** The years, genres and credited artists come from your files'
tags, so albums matched on MusicBrainz (Match on MusicBrainz, or Auto-match) are picked best.

**In your music apps too.** A Subsonic app that asks the server for similar songs (often
called "server autoplay", "radio" or "instant mix") gets the same picks.

## What goes online

Everything above works offline from your tags and your listening history, except similar
artists and AudioMuse-AI:

| Source | What it sends | Needs |
|---|---|---|
| **ListenBrainz** | The MusicBrainz IDs of the artists on the playing song, to labs.api.listenbrainz.org | MusicBrainz IDs in your tags. No account |
| **Deezer** | The playing artists' names, to api.deezer.com | Nothing. No account |
| **AudioMuse-AI** | The playing song's title and artist, to your own AudioMuse-AI server | Your AudioMuse-AI server, connected in Settings → Listening |

Each is a connection: off until you switch it on (in the setup step or Settings →
Connections), and never used when Codetta is set to stay offline (`CODETTA_OFFLINE`).
Last.fm isn't offered: it no longer gives out free API keys. *Up next* names the online
source that had a hand in the most songs, or "your library" when none did.

## Connecting AudioMuse-AI

[AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI) analyses your music through
your music server (Navidrome, Jellyfin and others). Once it has analysed your library:

1. In Codetta, open Settings → Listening and switch on **AudioMuse-AI**.
2. Enter its address as Codetta sees it, for example `http://192.168.1.50:8000`, or
   `http://audiomuse-ai-flask-app:8000` when both run on the same Docker network.
3. If AudioMuse-AI's sign-in is on, enter its API token: the `API_TOKEN` setting of the
   AudioMuse-AI container. Leave it empty when its sign-in is off.
4. Press **Save and test**.

AudioMuse-AI and Codetta find songs by title and artist, so they work best when both read
the same tags, which they do when your music server and Codetta share the music folder.
