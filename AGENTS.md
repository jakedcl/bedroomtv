# For AI agents

A Raspberry Pi that plays YouTube on a TV, with a web remote, an AI and a physical knob. [README.md](README.md) explains how to use it, how it works and how to set it up. The knob is in [docs/remote.md](docs/remote.md).

## Use SSH if it's available

Try this first:

    ssh -o BatchMode=yes bedroomtv 'systemctl --user is-active bedroomtv'

- **If it works,** use it. Check things on the real Pi, update it and read its logs yourself, instead of guessing or asking the owner to do it.
- **If it doesn't,** you can still edit the code and run the tests. Say you couldn't reach the Pi, and don't claim a change works on the TV. The owner may need Tailscale on, or the `bedroomtv` shortcut from the [README](README.md#set-it-up). Never ask for a password or a private key.

Over SSH:

| To | Run |
|---|---|
| See what the TV is doing | `ssh bedroomtv 'curl -s http://127.0.0.1:8090/api/state'` |
| Read the log | `ssh bedroomtv 'sudo journalctl _COMM=python3 _COMM=player.sh _COMM=chromium -n 50'` |
| Restart the remote and AI | `ssh bedroomtv 'systemctl --user restart bedroomtv'` |
| Restart the player | `ssh bedroomtv 'systemctl --user restart bedroomtv-player'` |

## Change it and put it live

1. Run the tests: `python3 -m unittest discover tests`
2. Compare with the TV: `python3 setup/deploy.py check`
3. Put it live with the fingerprint that printed: `python3 setup/deploy.py install FINGERPRINT`
4. If you changed `app/www/tv.html` or `app/youtube`, restart the player too.
5. Look at the result on the TV before saying it works. To undo: `python3 setup/deploy.py rollback`

`deploy.py` doesn't cover `setup/`. Changes to `setup-tv.sh` only reach the Pi when it's run there again.

## Rules

- **This repo is public.** Before every push, check for passwords, keys, emails, Wi-Fi names, addresses and personal notes. Keys live only on the Pi, in `~/bedroomtv`.
- Commit, push or go live only when the owner asks.
- Ask before erasing anything on the Pi or opening it to the internet.
- Someone may be watching. Check `/api/state` first, and don't restart the player or change the volume mid-video without asking.
- `tests/score.py` uses the real AI and the YouTube allowance of 100 searches a day, so don't run it casually.
- The Pi has 1 GB of RAM. Use Python's standard library and plain HTML, with no frameworks or build step, and keep TV effects to moving and fading.
- Keep changes small, and update the README or `docs/remote.md` when behavior changes.
- No AI attribution in commits.
