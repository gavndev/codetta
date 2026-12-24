[← README](../README.md)

# Codetta on your dashboard

Codetta can show its numbers on a home page like [Homepage](https://gethomepage.dev): how many songs and
albums you have, what's waiting in the Inbox, what Library health would like you to check, and what
you're playing.

## Homepage

1. In Codetta, open **Settings → Music apps & server → Dashboard** and switch it on.
2. Press **Copy for Homepage** and paste it into Homepage's `services.yaml`, under one of your groups.

It uses Homepage's own Custom API widget, so there's nothing to install. If Homepage can't reach the
address, change it to one it can: usually your server's IP and Codetta's port, such as
`http://192.168.1.50:8111/hooks/dashboard`.

## Any other dashboard

Ask for `/hooks/dashboard` with the header `Authorization: Bearer <your key>`. The answer is flat JSON:

| Field | What it is |
|---|---|
| `songs`, `albums` | How many are in your library |
| `artists` | Artists with an album of their own |
| `inbox` | Waiting in the Inbox |
| `health` | Things Library health suggests a look at |
| `playing` | `true` while you're playing something, in a music app or in Codetta |
| `now_playing` | "Artist - Title", or "Nothing playing" |
| `title`, `artist`, `player` | The same in parts, and where it's playing |
| `version` | Codetta's version |

The totals are worked out at most every 30 seconds, so asking often costs nothing.

## The key

The key only reads these numbers. It can't play, search or change anything, and it isn't your password or
your music apps' password. **Make a new key** stops the old one working; switching the dashboard off
removes it.

What's playing is only ever yours. What the other people on your Codetta play isn't shown.
