# Bedroom TV

A Raspberry Pi 3 B+ that plays YouTube fullscreen on a small TV, with a phone remote, an AI that finds videos, and a homemade knob you can talk to.

![The guide on the TV](docs/screenshots/guide.jpg)

- **Ask for anything.** "Kobe's 81 point game", "something calm", "more like this". Claude searches YouTube, suggests the best match, and shows its steps as it goes.
- **Use any phone.** It's a web page, so there's no app. Friends on the same Wi-Fi scan a code on the TV to join in.
- **Or use the knob.** An ESP32-S3 with a knob and a small screen. Turn it for the volume, press it for the guide, hold it to talk.
- **Light enough for 1 GB of RAM.** Python's standard library and plain HTML pages, with no frameworks and no build step.

| Suggests | Adds to the queue | Player |
|---|---|---|
| ![A suggestion on the phone](docs/screenshots/phone-suggestion.jpg) | ![A video added to the queue](docs/screenshots/phone-added.jpg) | ![The player and queue on the phone](docs/screenshots/phone-player.jpg) |

| Hold the knob and talk | It answers on the TV |
|---|---|
| ![The words showing up on the TV as you talk](docs/screenshots/voice.jpg) | ![The AI's suggestion on the TV](docs/screenshots/suggestion.jpg) |
| **Ideas in the guide** | **A code for guests** |
| ![Ideas from the AI in the guide](docs/screenshots/ideas.jpg) | ![A QR code for guests on the TV](docs/screenshots/guest-code.jpg) |

| **When the knob connects** |
|---|
| ![What the TV shows when the physical remote reconnects](docs/screenshots/knob-splash.jpg) |

![The remote on a laptop](docs/screenshots/laptop.jpg)

![The knob and screen on a breadboard](docs/remote/photo-top.jpg)

The screenshots are from a demo on a Mac, with scripted AI answers and a made-up guest code. The videos and thumbnails belong to their owners.

- [Use it](#use-it)
- [How it works](#how-it-works)
- [Change it](#change-it)
- [Set it up](#set-it-up)
- [The Pi](#the-pi): log in, see its desktop, fix problems
- [How I built and tested the AI](docs/case-study.md)
- [Build the knob](docs/remote.md)

## Use it

- **Your own devices:** http://bedroomtv with [Tailscale](https://tailscale.com) on, from anywhere. No code.
- **Guests:** join the same Wi-Fi, open http://bedroomtv.local:8080 and tap "Show a code on the TV", or scan the code on the TV. A guest stays in for 12 hours, or until the Pi restarts or is updated.
- **The physical remote:** turn it for the volume and press it for the guide. Press twice for next. Hold it and talk into a USB microphone on the Pi to ask the AI.
- **At the Pi:** double-click **Play TV** on its desktop. Alt+F4 closes the videos.

Nothing plays by itself when the Pi turns on. Once started, the TV opens on its guide: what's on, your queue with the time each video starts, the videos you watched lately (kept 30 days in `recent.json` on the Pi), your playlists and a few ideas from the AI. Opening it pauses the video, and going back plays it from the same spot. The guide comes back when the queue runs out. Playlists repeat until you pick something else.

The remote has play, pause, skip, scrub, volume, on and off, a queue you can reorder, and saved playlists. The box at the bottom takes typing or dictation:

- **Put a page of your own in the guide,** like a dashboard. Press it for a grid of its pages, press one to open it, turn the knob for the next one, and press again to come back. The live view and the AI's pictures are off while a page is up, but anyone in the room can open it. Its address stays on the Pi: `ssh bedroomtv 'python3 bedroomtv/server.py --page Dashboard https://example.com "Overview=/" sales "Site traffic=analytics"'`. If it needs a password, type it on the TV over remote desktop or with a keyboard.
- **Use a mouse,** plugged in or over remote desktop. Scroll and click in the guide, click a video playing in the TV's own player to open the guide, and right-click a page of your own to come back.
- **Ask for anything on YouTube:** "Kobe's 81 point game", "something calm", "more like this". Claude searches YouTube and offers the best match, with a few more to follow it. The TV and the phone show each step, and the other results stay on the phone to pick from. It also takes "next", "volume 40", a saved playlist's name, "add … to the queue", or a YouTube link. A playlist link is saved to the list.
- **It reads how you ask:** hand it the choice ("put something on like this", "throw on some jazz") and it picks and plays. Mention something you'd like while a video is on ("I've been wanting to see that", "after this") and Claude adds it to the queue by itself, says so, and offers to play it now. Search for something ("Mac Miller Tiny Desk", "show me…", or any question) and it only suggests, on a card with play now, play next, add to the queue, or another way to go. Whatever it does gets a card, usually with an undo. "Take it out" removes what it just added.
- **It starts the conversation:** when you open the remote, Claude looks at the TV (a small picture of the video, its description and chapters), says in one line what you're watching and offers what to watch next. Tap "What's on right now?" to hear more. With the TV off, the ideas are based on what you've asked for in the last 30 days. The start screen also says what the AI can do.
- **Live view:** the player on the remote shows the TV itself, a new picture every couple of seconds. It only runs while you can see the player, and stops after 3 minutes without a touch. It adds a few percent to the Pi's load.
- **The conversation:** your last 12 AI requests are saved on the Pi (`~/bedroomtv/chat.json`), so they survive a refresh or a power cut. What you say into the remote or type on another device joins the same conversation, live. Each of your devices also keeps a copy in its browser, so the page opens with the conversation already there. "New chat" clears them and what Claude remembers. Guests don't see them.
- **The search icon:** a plain YouTube search with your own words. Tap a result to play it, or add it to the queue. The TV shows what you add, and what's up next near the end of each video in the queue. This doesn't use Claude.

Playlists must be public or unlisted. When an owner only allows a video on youtube.com, the player opens it there. Ads get skipped as soon as YouTube shows its Skip button; ones without it play through. That takes the Pi about 10 to 20 seconds.

## How it works

| Folder | What's in it |
|---|---|
| `app/` | What runs on the Pi |
| `remote/` | The program on the physical remote |
| `setup/` | Scripts to set up the card, the Pi and the Mac |
| `tests/` | Tests for the code, and `score.py` for the AI's picks |

- `app/server.py` runs all the time (`systemctl --user status bedroomtv`). It serves the pages in `app/www` and passes the remote's commands to the player page. `run()` is the full list of things the remote and the AI can do. Each open remote keeps a line to `/api/live`, which tells it about changes right away.
- The player is Chromium in fullscreen, as `bedroomtv-player`. It only runs when started. If it stops answering, the server restarts it by itself after 20 to 90 seconds and picks up the last request. The log says when that happens.
- `app/ai.py` sends requests to Claude and YouTube search. `app/journal.py` keeps the journal of them. `app/screen.py` takes the pictures of the TV.
- `app/youtube` is a small Chromium add-on that plays videos on youtube.com when they're blocked elsewhere, and presses Skip on ads It also opens your own page from the guide.
- Port 8090 only answers inside the Pi, and Tailscale passes your devices through to it. Port 8080 is open to the home Wi-Fi for guests. Neither is open to the internet.

On the Pi, `~/bedroomtv-code` is the copy the installer works from. Updates refresh its app files too, so running the installer again doesn't bring back old ones. The installer puts what runs in `~/bedroomtv`, which also holds what exists nowhere else: the keys, saved playlists, journal and scores.

### The AI

It uses Claude Haiku 5.5 and stops after 100 requests a day (`PER_DAY` in `app/ai.py`), guests and plain searches included. Looks at the TV have their own limit of 200 a day (`LOOKS_PER_DAY`) and send Claude a small picture of the video, except while a guest code is showing. "Pause", "next" and the other simple commands don't use the AI. Without keys, everything else still works.

Holding the physical remote's knob records from the USB microphone on the Pi. Cloudflare's Workers AI (Whisper) turns that into words, up to 300 times a day (`HEARD_PER_DAY`), and Nova-3 gives the words shown on the TV while you talk (`LIVE_PER_DAY`). Together they should fit in the free allowance. The recording isn't kept on the Pi. A USB headset is only used for its microphone: `~/.config/wireplumber/wireplumber.conf.d/50-tv-sound.conf` keeps the sound on the TV.

Owner and guest follow-ups use separate lists of five requests and separate video offers and screen suggestions. Guests with overlapping passes share one list in memory. The next guest starts fresh after all passes expire. Only the owner’s chat survives a restart.

The daily counters survive service restarts in `journal/usage.json` and reset at midnight on the Pi. If the server can't read or save the counters, it stops AI requests and searches until it can track usage again. The playback buttons still work. The eval runs in a separate process with its own search limit.

It needs two keys, and a third for talking to it, saved only on the Pi in `~/bedroomtv/keys.json`. To add or change them, run this on the Mac and paste each key when asked. Add `claude`, `youtube` or `cloudflare` at the end to be asked for only that one:

    ssh -t bedroomtv python3 bedroomtv-code/setup/add-keys.py

- **Claude:** https://platform.claude.com/settings/keys. It's paid separately from a Claude plan. Set a low spending limit there.
- **YouTube:** in Google Cloud, turn on [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com), then make an API key at https://console.cloud.google.com/apis/credentials and limit it to that API. Free, up to 100 searches a day. They reset at midnight Pacific time.
- **Cloudflare:** in the [dashboard](https://dash.cloudflare.com), Workers AI > REST API > Create a Workers AI API Token. The account ID it asks for is in the dashboard's address.

### The physical remote

An ESP32-S3 with a knob and a small screen. The parts, every wire, photos, how to load it and what to do if it breaks or gets lost are in [docs/remote.md](docs/remote.md).

It uses its own key, in `~/bedroomtv/remote.key` on the Pi, which can only play, pause, skip, go back, change the volume, have the Pi listen and do what it hears, and read what the screen shows. The board also stores its key and the Wi-Fi password, so anyone who takes the board could read them. If it's lost, run `python3 setup/remote.py forget`.

## Change it

GitHub Actions runs the offline unit tests on pushes to `main` and pull requests targeting it. Run the same tests on the Mac with

    python3 -m unittest discover tests

### Update an existing Pi

From the repo root on the Mac, compare the installed files with this checkout.

    python3 setup/deploy.py check

Review the file list and reconcile any edits made directly on the Pi before continuing. Use the installed fingerprint printed by `check`. If the Pi changes again, the install stops.

    python3 setup/deploy.py install FINGERPRINT

The script saves one previous release in `~/bedroomtv-previous.zip`, replaces only the listed app and scorer files, then restarts the remote. If installation or the restart fails, it tries to put the previous release back. Keys, settings, conversation, counters, journal and scores stay in place. Guests need a fresh code. Check the remote at http://bedroomtv after the restart. To restore the previous release manually, run

    python3 setup/deploy.py rollback

The TV shows a confirmation when you add a video and an Up next card near the end of longer queued videos.

The TV's glass cards don't blur the live video, because that made the Pi drop four times as many frames. Keep new effects to moving and fading.

Changes to `app/www/tv.html` or `app/youtube` show up once the player is closed and started again.

### How good are the picks?

`tests/score.py` tries 34 fixed requests with the real Claude and YouTube and says which ones went wrong. Run it on the Pi before and after changing the instructions, tools or model in `app/ai.py`:

    ssh bedroomtv python3 bedroomtv/score.py

- The [December 27 baseline](evals/2026-12-27T173303Z-5d0d8a4fa757.json) passed 30 of 34 automatic checks in 23.9 seconds on the Pi. Median request time was 2.9 seconds and estimated Claude cost was $0.0219. Playback is simulated.
- The [prompt revision](evals/2026-12-27T173943Z-5d0d8a4fa757.json) passed 31 of 34 in 23.6 seconds. Three cases recovered and two regressed.
- The [third run](evals/2026-12-27T184909Z-5d0d8a4fa757.json) passed 33 of 34 in 23.6 seconds after changes to highlight ranking, song queues and follow-ups. These are automatic checks on the same development set.
- The [fourth run](evals/2026-12-27T185127Z-5d0d8a4fa757.json) passed 34 of 34 automatic checks in 21.7 seconds. Six cases also need human review.
- The same AI passed [17 of 18 fresh requests](evals/2026-12-27T185323Z-d6bc53eed91b.json) on its first attempt. The [holdout](tests/holdout.py) is separate from the 34 tuning requests. After a change to version switching, the [repeat run](evals/2026-12-27T185548Z-ee9c0b688947.json) passed 18 of 18.
- The first run in a week uses about 25 of the 100 free YouTube searches a day, which the remote needs too. It stops at 40 a day, and requests it can't run show as "skip".
- "LOOK" marks requests with no single right answer, so read those picks yourself.
- The same request can go differently from one run to the next, so a change of one or two isn't proof.
- When a pick goes wrong, add that request to `CASES`.

To save a [summary](evals/README.md), run this from the clean checkout you installed on the Pi. The Pi has no Git history, so check that the installed code matches this commit first. This runs the eval once in place of the command above.

    ssh bedroomtv python3 bedroomtv/score.py --commit "$(git rev-parse HEAD)"

Only a run with no filter and no skips writes a summary. Copy the single JSON file printed at the end back to the repo with `scp bedroomtv:bedroomtv/evals/FILENAME.json evals/`, replacing `FILENAME.json` with its name.

A separate `score.py --injection` run uses three made-up search results with instructions in the title or channel. It calls real Claude and costs money. Run it only with approval. It plays nothing and leaves the 34-request baseline unchanged.

### Check usage

For seven days of totals and today's two counters without any request text, run

    ssh bedroomtv python3 bedroomtv/journal.py --status

Manual searches use the daily budget but have no journal entry. Automatic looks and suggestions have their own counter. The Pi also keeps a private journal of AI requests: what was asked, the searches and results, the pick, how long it took and what it cost. Files are deleted after 30 days. For guests it only keeps times and costs, never what they asked. To read the last 7 days:

    ssh bedroomtv python3 bedroomtv/journal.py

## Set it up

You need a Raspberry Pi 3 B+ or newer, a microSD card, a TV with HDMI and a Mac. The physical remote and the microphone are optional. I've only run it on a 3 B+.

1. In Raspberry Pi Imager, choose your Pi, then "Use custom" and the Raspberry Pi OS desktop image (32-bit on a Pi 3), then the card. This erases the card.
2. Plug the card back in and run this. It asks for the Wi-Fi name and password and a new password for the Pi. `PI_KEY` is your SSH public key, and `PI_TIMEZONE` is optional.

       PI_USER=pi PI_KEY=~/.ssh/id_ed25519.pub PI_TIMEZONE=America/New_York bash setup/card-settings.sh

3. Add the Pi to `~/.ssh/config` on the Mac, with the same user name and key. Every command here uses this name.

       Host bedroomtv
         HostName bedroomtv.local
         User pi
         IdentityFile ~/.ssh/id_ed25519
         IdentitiesOnly yes

4. Start the Pi with the card. From the repo, replace `PLAYLIST LINK` with a YouTube playlist to start with, and run this for the first setup. It also installs Chromium.

       rsync -a --exclude __pycache__ app setup tests bedroomtv:bedroomtv-code/ && ssh bedroomtv "bash bedroomtv-code/setup/setup-tv.sh 'PLAYLIST LINK'"

5. For your own remote at http://bedroomtv, [install Tailscale](https://tailscale.com/download/linux) on the Pi, run `sudo tailscale up --hostname=bedroomtv`, and open the link it prints. Then run the command from step 4 again. To log in from anywhere, change `HostName` in step 3 to `bedroomtv`.
6. Add the keys, as in [The AI](#the-ai).
7. To build the knob, follow [docs/remote.md](docs/remote.md).

## The Pi

### Log in

    ssh bedroomtv

The card setup turns off passwords over SSH, so only your key gets in. It also lets that user run `sudo` without a password. Keep the Pi off the open internet: the remote is built for your Wi-Fi and Tailscale.

### See and control its desktop

Run `bash ~/bedroomtv-code/setup/setup-desktop.sh` on the Pi, then connect to `bedroomtv` with TigerVNC. It only works over Tailscale, and what you do shows on the TV too. Add `--off` to turn it off. The Mac's own Screen Sharing app doesn't work with it.

`bash setup/make-mac-app.sh YOUR_PI_USER` makes a Mac app that opens it, and explains how to save the password in the Keychain.

### Settings and problems

- **Log:** run `sudo journalctl _COMM=python3 _COMM=player.sh _COMM=chromium -n 50` on the Pi.
- **Start the videos when the Pi turns on:** run `bash ~/bedroomtv-code/setup/setup-tv.sh --autostart-on` on the Pi (or `--autostart-off`).
- **Power and heat:** a weak cable made the Pi slow. `vcgencmd get_throttled` should say `0x0`. `0x80000` means it got too hot at some point since it was turned on.
- **Sound** goes to the TV because the headphone jack is turned off in `/boot/firmware/config.txt`.

## License

[MIT](LICENSE). This isn't affiliated with YouTube, Google or Anthropic.
