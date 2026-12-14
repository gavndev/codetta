[← README](../README.md)

# Play Codetta on Alexa

Your Echo can play your own library from Codetta: "Alexa, open home jukebox", then "play the
album ICEMAN by Drake". It works through **[AskNavidrome](https://rosskouk.github.io/asknavidrome)**,
a free, open-source Alexa skill for any Subsonic server. Codetta is one, so nothing needs
changing in Codetta.

Tested end to end on an Echo Dot with Alexa+. It takes about half an hour, most of it in Amazon's
developer console.

**You need:**

- Codetta 0.19.7 or newer. Older versions could pick the wrong artist ("Birdman feat. Drake"
  instead of "Drake"), and the skill then couldn't find the album.
- An Echo (or any Alexa device) and a free Amazon developer account **on the same Amazon account**.
- A way to reach Codetta from the internet over HTTPS **on port 443** with a real certificate.
  Amazon's servers call the skill, and your Echo streams the music from outside your home
  network. [Tailscale Funnel](#make-it-reachable-with-tailscale-funnel) does this without opening
  ports on your router. A reverse proxy (Caddy, Nginx Proxy Manager, Traefik) with a domain also
  works.

## How it fits together

```
"Alexa, open home jukebox"
   → Amazon → https://your-server/        AskNavidrome (the skill's service)
                                              → https://your-server/rest   Codetta's music-app API
   ← Echo streams the song from https://your-server/rest/stream
```

Only two things need to be public: AskNavidrome, and Codetta's `/rest` music-app API. Codetta's
web page, settings and everything else can stay private.

## 1. A Codetta account just for Alexa

AskNavidrome keeps its password in plain text on a service that faces the internet, so don't give
it yours.

1. In Codetta, open **Settings → People** and add someone called `alexa` with any password. Leave
   **Manages the library** off: Alexa only needs to play.
2. **Settings → Music apps** must be on (it's where music apps sign in).
3. Sign in as `alexa` once (a private window is easiest) and copy the **music-app password** from
   their **Settings → Music apps**. AskNavidrome signs in with that, not the normal password.

Favourites and plays from Alexa go to the `alexa` account, not yours.

## 2. Create the skill in Amazon's developer console

Sign in at [developer.amazon.com/alexa/console/ask](https://developer.amazon.com/alexa/console/ask)
with **the same Amazon account as your Echo**, then **Create Skill**:

1. **Name:** anything (it's only shown in the console). **Primary locale:** the same language as
   your Echo, exactly: "English (US)" and "English (UK)" are different. Echos are English (US)
   unless you changed them.
2. **Experience:** Other → **Custom** model, **Provision your own** hosting, **Start from scratch**.
3. **Interaction Model → JSON Editor:** delete everything and paste
   [alexa.json](https://github.com/rosskouk/asknavidrome/blob/main/alexa.json) from AskNavidrome.
   **Before saving, change line 4** to the name you'll say (see the next section):
   ```json
   "invocationName": "home jukebox",
   ```
   Then **Save**.
4. **Interfaces:** turn on **Audio Player**, then **Save**.
5. **Endpoint:** choose **HTTPS** and enter your public address, e.g.
   `https://your-server.your-tailnet.ts.net/`. For the certificate, choose **"My development
   endpoint has a certificate from a trusted certificate authority"** (Tailscale and Let's Encrypt
   certificates are). **Save**.
6. **Build skill**, and wait for "Build successful".
7. Copy the **Skill ID** (under the skill's name in the list of skills, `amzn1.ask.skill.…`).

**Never publish the skill.** A development skill works only on your own account's devices; a
published one would let anyone play your music.

### Pick a name Alexa can hear

The invocation name is what you say to reach the skill, and it has to be **everyday English
words**. Alexa hears made-up words as something else: "my codetta" came out as "my code data" and
never reached the skill. These work: **home jukebox**, **music box**, **home stereo**,
**record shelf**. Use two or three words, lower case, no brand names.

## 3. Run AskNavidrome

As a Docker Compose stack (in Dockge, Portainer or a folder of its own):

```yaml
services:
  asknavidrome:
    image: ghcr.io/rosskouk/asknavidrome:v0.10
    container_name: asknavidrome
    restart: unless-stopped
    network_mode: host   # see the note below
    environment:
      NAVI_SKILL_ID: "amzn1.ask.skill.…"          # from step 2
      NAVI_URL: "https://your-server.your-tailnet.ts.net"   # your public address, no slash at the end
      NAVI_PORT: "443"
      NAVI_API_PATH: "/rest"
      NAVI_API_VER: "1.16.1"
      NAVI_USER: "alexa"
      NAVI_PASS: "the alexa account's music-app password"
      NAVI_SONG_COUNT: "50"
      NAVI_DEBUG: "0"   # 1 logs every request, handy while setting it up
```

It listens on port 5000. Its log should say **"Successfully connected to Navidrome"**: that's
Codetta (AskNavidrome calls every server Navidrome).

`NAVI_URL` is both where AskNavidrome finds Codetta and the address your Echo streams from, so it
has to be the **public** address, not `http://codetta:8111`.

**Why `network_mode: host`:** with Tailscale Funnel, a container on Docker's own network can't
reach the public address of the machine it runs on ("connection refused"). Host networking fixes
that. With a reverse proxy on another machine you can use normal `ports: ["5000:5000"]` instead.

## Make it reachable with Tailscale Funnel

Funnel puts chosen paths of one machine on the internet at its `https://<machine>.<tailnet>.ts.net`
address, with a real certificate, on port 443.

1. Allow Funnel for the machine once: run any `tailscale funnel` command and open the link it
   shows, or add `{"target": ["autogroup:member"], "attr": ["funnel"]}` to `nodeAttrs` in your
   tailnet's access controls.
2. Put the skill at `/` and only Codetta's music-app API at `/rest`:
   ```sh
   sudo tailscale funnel --bg --https=443 --set-path=/ http://127.0.0.1:5000
   sudo tailscale funnel --bg --https=443 --set-path=/rest http://127.0.0.1:8111/rest
   ```
   (Use Codetta's port if it isn't 8111.)
3. Check from your phone with Tailscale **off** and on mobile data:
   `https://<machine>.<tailnet>.ts.net/rest/ping.view` should show a short Codetta answer
   (an error about a missing `u` is fine: it means Codetta answered). The address `/` alone shows
   **405 Method Not Allowed**, which is normal for the skill.

**Something else on port 443?** Funnel needs the machine's port 443 for itself. Pi-hole is a common
one (with host networking it serves its admin page over HTTPS on 443). Move it, e.g. for Pi-hole
add `FTLCONF_webserver_port=80o,9443os,[::]:80o,[::]:9443os` to its environment and redeploy.
If AskNavidrome's log shows a certificate for `pi.hole` (or anything that isn't your
`ts.net` name), this is why.

To turn it off later: `sudo tailscale funnel reset`.

## 4. Try it

**In the console first** (Test tab, set to **Development**), type:
`ask home jukebox to play the album ICEMAN by Drake`. It should answer "Playing ICEMAN by Drake".
The console shows what the skill sent back, which makes it the place to fix things.

**Then on your Echo**, in two steps (Alexa+ otherwise tends to send music requests to Amazon Music):

1. "Alexa, open **home jukebox**"
2. "Play the album **ICEMAN** by **Drake**"

The Alexa app on your phone can't play from skills like this one; use an Echo.

### What you can say

The skill understands these patterns, worded exactly like this:

| To play | Say |
|---|---|
| An album | "play the album *ICEMAN* by *Drake*" |
| A song | "play *Nokia* by *Drake*" |
| An artist | "play songs by *Drake*" |
| A genre | "play *hip hop* music" |
| A playlist | "play the *Gym* playlist" (add each playlist's name to the skill's `playlist_names` slot type in the console, then build again) |
| Your favourites | "play my starred songs" (the `alexa` account's favourites) |
| Anything | "play random songs" |

Also: next, previous, pause, resume, "what is playing", "star this song".

## When it doesn't work

| What happens | Why, and the fix |
|---|---|
| "The requested skill did not provide a valid response" | Amazon can't reach AskNavidrome: check the Endpoint address, that the container runs, and that Funnel (or your proxy) is on. |
| "I'm not quite sure how to help you with that" on the Echo, but the console works | Alexa didn't hear the invocation name. Check what it heard in the Alexa app → Settings → Alexa Privacy → Review Voice History, and pick plainer words. |
| It plays from Amazon Music instead | Open the skill first ("Alexa, open home jukebox"), then ask. |
| "Sorry, I didn't get that" | The sentence isn't one of the patterns above ("play the iceman album by Drake" isn't; "play the album iceman by Drake" is). |
| "I couldn't find a song called …" when it's there | You used the song pattern for an album, or Codetta is older than 0.19.7. |
| The skill isn't found on the Echo at all | The Echo's language must match the skill's locale exactly, and the Echo must be on the same Amazon account as the console. Development skills are listed in the Alexa app → Skills & Games → Your Skills → Dev. |
| AskNavidrome's log says `CERTIFICATE_VERIFY_FAILED` | Something other than Funnel or your proxy answers on port 443 (see Pi-hole above). |
| AskNavidrome's log says `Connection refused` | The container can't reach the public address: use `network_mode: host`. |
