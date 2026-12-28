# Bedroom TV

I built a phone remote for the Raspberry Pi 3 B+ connected to my bedroom TV. I can dictate “2008 Lakers highlights,” watch the search progress on my phone, then ask for “more like this” while YouTube plays full screen. Guests can use their own phones without creating an account.

## Which requests need a model?

The Pi has 1 GB of RAM and already runs Chromium. I used Python’s standard library for the [server](../app/server.py) and made HTTPS requests directly to keep the model SDK out of that memory budget.

The server tries simple rules first. “Volume 40” goes straight to the volume control. That saves a network round trip, costs nothing and works even without API keys. “Play Umi Says by Most Deaf” takes a different path. The model can interpret the dictation error, search for Mos Def and choose from the results.

The [request handler](../app/ai.py) gives Claude seven tools. It can search YouTube, pick results, play a saved playlist, control playback, adjust volume, look at the TV or answer a question. A general request gets a suggestion card. “Yes” can play the offered video without another search. The server maps numbered picks to actual video IDs. Only tool calls can trigger actions, so a sentence like “I paused it” has no effect on playback. Each request gets up to four model calls, which limits the time and money spent on repeated searches.

## Sharing the remote and recovering playback

A guest on the home network enters a four-digit code shown on the TV. Five wrong guesses exhaust the code. A successful entry grants up to 12 hours of access. Guests share a short follow-up history in memory, separate from my chat and screen suggestions. The [journal](../app/journal.py) keeps timing, usage and failure information for guests and omits their words.

A running browser can still have a frozen player page. The server waits 20 seconds after a disconnect or 90 seconds without a status report from a connected page. If the player service is still active, it restarts the player and retries the pending or last playback command. Checking the service first keeps a deliberately closed player closed.

## How I check the picks

Two uploads can share a title. The [scorer](../tests/score.py) checks the ID sent to the player so it grades the right upload. It runs 34 fixed requests against real services with simulated playback. Six need a human judgment too. A test can check that “more like this” produced three choices and avoided the current song. It takes a listener to judge whether the choices fit.

The remote caps requests to the AI and manual searches at 100 combined per day. Screen descriptions and automatic suggestions share a separate limit of 200. The server saves both counts before making the call so a restart can’t reset the budget. The journal estimates cost from token counts. The [evaluation summaries](../evals/README.md) pair automatic pass counts with latency and cost, so I can compare changes on the same requests.

The [December 27 baseline](../evals/2026-12-27T173303Z-5d0d8a4fa757.json) passed 30 of 34 automatic checks in 23.9 seconds with four workers. Median latency was 2.9 seconds, the slowest request took 4.6 seconds and Claude cost about $0.022. The scorer reused 15 searches and made 11 new ones.

One miss exposed a question about the test itself. A dinner music request produced one playlist, while the test expected three queue entries. A playlist can contain hours of music. I’d score playlist selection separately from queue length before using that result to change the prompt.

I revised the instructions for misheard names, saved playlists, team highlights and background music. The [next run](../evals/2026-12-27T173943Z-5d0d8a4fa757.json) passed 31 of 34 at about $0.023. Three earlier misses passed, two new ones failed, and the team request still ranked a player reel first. A one-point gain on the same development set is too small to establish improvement.

I added a ranking check for team and year and let the model reconsider a short song queue or repeated subject once before acting. The [third run](../evals/2026-12-27T184909Z-5d0d8a4fa757.json) passed 33 of 34 at about $0.028. The one miss found the right song but offered it instead of playing it. Checking the action caught a failure that title matching alone would have missed.

I added a check for explicit play commands when the title matches and the artist has a similar spelling. The [fourth run](../evals/2026-12-27T185127Z-5d0d8a4fa757.json) passed all 34 automatic checks at about $0.026. I then froze 18 new requests and ran the same AI once. It passed [17 of 18](../evals/2026-12-27T185323Z-d6bc53eed91b.json) with a 2.8-second median. The miss was another action error. It found the acoustic version but only suggested it when asked to switch. After I added a check for explicit version switches, [all 18 passed on a rerun](../evals/2026-12-27T185548Z-ee9c0b688947.json). Only the first run tested unseen requests. This small synthetic test doesn’t establish everyday accuracy.
