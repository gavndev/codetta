[← README](../README.md) · [Listen in your music apps](music-apps.md)

# OpenSubsonic API support

For people writing music apps. Codetta answers the Subsonic API (version 1.16.1) with the
[OpenSubsonic](https://opensubsonic.netlify.app/) additions at `/rest/`, in JSON and XML, over GET
or a form POST. How to turn it on and connect an app is in [Listen in your music apps](music-apps.md).

Every response carries `openSubsonic: true`, `type: "codetta"` and `serverVersion`.

## Signing in

- Token and salt (`u`, `t`, `s`), or the password itself (`u`, `p`, plain or `enc:`)
- An API key (`apiKey`), the same value as the app password
- The password is the **app password** from Settings → Music apps, never the Codetta password.
  Each person added in Settings → People has their own, with their own stars, plays and playlists.

## Extensions

What `getOpenSubsonicExtensions` reports:

| Extension | Version |
|---|---|
| `apiKeyAuthentication` | 1 |
| `formPost` | 1 |
| `songLyrics` | 1 |
| `transcodeOffset` | 1 |
| `indexBasedQueue` | 1 |

## Endpoints

| Area | Endpoints |
|---|---|
| System | `ping`, `getLicense`, `getOpenSubsonicExtensions`, `getUser`, `getScanStatus`, `startScan` (owner only) |
| Browsing | `getMusicFolders`, `getIndexes`, `getMusicDirectory`, `getArtists`, `getArtist`, `getAlbum`, `getSong`, `getGenres` |
| Lists | `getAlbumList`, `getAlbumList2`, `getRandomSongs`, `getSongsByGenre`, `getStarred`, `getStarred2`, `getNowPlaying`, `getTopSongs` |
| Search | `search2`, `search3` (an empty query returns everything, for apps that sync the library) |
| Playing | `stream`, `download`, `getCoverArt`, `getLyrics`, `getLyricsBySongId` |
| Your listening | `star`, `unstar`, `setRating`, `scrobble` |
| Playlists | `getPlaylists`, `getPlaylist`, `createPlaylist`, `updatePlaylist`, `deletePlaylist` |
| Queue and bookmarks | `getPlayQueue`, `savePlayQueue`, `getPlayQueueByIndex`, `savePlayQueueByIndex`, `getBookmarks`, `createBookmark`, `deleteBookmark` |
| More about music | `getArtistInfo`, `getArtistInfo2`, `getAlbumInfo`, `getAlbumInfo2`, `getSimilarSongs`, `getSimilarSongs2` |

`getInternetRadioStations`, `getPodcasts`, `getNewestPodcasts` and `getShares` answer with empty
lists, so apps that ask for them carry on. `getAvatar` and anything else answer with error 70.

## Good to know

- **Transcoding:** `stream` converts to MP3, Opus or AAC when an app asks for a format or a lower
  bitrate, and honours `timeOffset`. Otherwise it sends the original file, with range requests.
- **Similar songs** come from [Autoplay](autoplay.md): the same picks Codetta's own player makes.
- **Mixes** appear as playlists whose names and IDs stay the same from day to day.
- **Nothing here changes files.** Stars, ratings, plays, playlists, the queue and bookmarks are kept
  in Codetta's own database.
- **Advanced mode's log** notes, once per app, each kind of request an app makes and anything it
  asks for that Codetta doesn't answer. It's the quickest way to see why a feature isn't working.

Something an app needs that's missing? [Open an issue](https://github.com/gavndev/codetta/issues)
saying which app and which request.
