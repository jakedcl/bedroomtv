#!/usr/bin/env bash
# Lets you see and control the Pi's desktop from another device, over Tailscale only.
# Run on the Pi as your normal user, after Tailscale is signed in. Turn it off with --off.
set -euo pipefail

if [ "${1:-}" = "--off" ]; then
  sudo tailscale serve --tcp=5900 off || true
  sudo raspi-config nonint do_vnc 1
  echo "Remote desktop is off."
  exit 0
fi

conf=/etc/wayvnc/config
# Listen only inside the Pi. Tailscale passes connections in from your own devices.
sudo sed -i 's/^address=.*/address=127.0.0.1/' "$conf"
sudo raspi-config nonint do_vnc 0
sudo tailscale serve --bg --tcp=5900 tcp://127.0.0.1:5900
echo "Remote desktop is on."
