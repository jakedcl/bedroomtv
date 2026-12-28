#!/usr/bin/env bash
# Sets up a fullscreen YouTube playlist player, with a Play TV icon on the desktop
# and a remote for your phone at http://bedroomtv (over Tailscale). Guests on
# the same Wi-Fi use http://bedroomtv.local:8080 and a code shown on the TV.
# For routine updates use setup/deploy.py from the Mac to keep a rollback copy.
# Run on the Pi as your normal user (not root). Safe to run again, e.g. to change playlist:
#   bash setup-tv.sh 'https://www.youtube.com/playlist?list=...'
# Start the videos whenever the Pi turns on, or stop doing that:
#   bash setup-tv.sh --autostart-on
#   bash setup-tv.sh --autostart-off
set -euo pipefail

code=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
app="$HOME/bedroomtv"
autostart="$HOME/.config/labwc/autostart"
marker='# bedroomtv'

[ "$(id -u)" -ne 0 ] || { echo "Run this as your normal user, without sudo." >&2; exit 1; }

remove_autostart() {
  if [ -f "$autostart" ]; then sed -i "/$marker\$/d" "$autostart"; fi
}

case "${1:-}" in
  --autostart-on)
    [ -x "$app/start.sh" ] || { echo "Set a playlist first." >&2; exit 1; }
    mkdir -p "$(dirname "$autostart")"
    remove_autostart
    echo "\"$app/start.sh\" & $marker" >> "$autostart"
    echo "The videos will start when the Pi turns on."
    exit 0 ;;
  --autostart-off)
    remove_autostart
    echo "The videos won't start by themselves."
    exit 0 ;;
esac

# Accept a playlist link, a video link with list=, or a bare playlist ID.
id=${1:-}
case "$id" in *list=*) id=${id#*list=}; id=${id%%[&#]*} ;; esac
[[ "$id" =~ ^[A-Za-z0-9_-]{10,}$ ]] || { echo "Usage: bash setup-tv.sh 'PLAYLIST LINK' (keep the quotes)" >&2; exit 1; }

for cmd in labwc wlr-randr python3 raspi-config; do
  command -v "$cmd" >/dev/null || { echo "Missing: $cmd. Is this Raspberry Pi OS with desktop?" >&2; exit 1; }
done

# This version of Raspberry Pi OS comes without a browser.
if ! command -v chromium >/dev/null; then
  sudo apt-get update
  sudo apt-get install -y chromium
fi

# Draws the code guests scan.
command -v qrencode >/dev/null || sudo apt-get install -y --no-install-recommends qrencode

# Takes the small pictures of the TV for the live view.
command -v grim >/dev/null && python3 -c 'import PIL' 2>/dev/null || sudo apt-get install -y --no-install-recommends grim python3-pil

mkdir -p "$app/www" "$app/youtube" "$HOME/.config/systemd/user"
install -m 755 "$code/app/server.py" "$app/server.py"
install -m 644 "$code/app/ai.py" "$code/app/journal.py" "$code/app/screen.py" "$code/tests/score.py" "$app/"
install -m 644 "$code"/app/youtube/* "$app/youtube/"
install -m 644 "$code"/app/www/* "$app/www/"
python3 "$app/server.py" --playlist "$id"

# A USB headset is only used for its microphone. The TV's sound stays on the TV.
mkdir -p "$HOME/.config/wireplumber/wireplumber.conf.d"
cat > "$HOME/.config/wireplumber/wireplumber.conf.d/50-tv-sound.conf" <<'EOF'
monitor.alsa.rules = [
  {
    matches = [ { node.name = "~alsa_output.usb-.*" } ]
    actions = { update-props = { node.disabled = true } }
  }
]
EOF

cat > "$app/player.sh" <<EOF
#!/usr/bin/env bash
# Written by setup-tv.sh. Start it with start.sh, so the remote can stop it.
# Raspberry Pi OS makes Chromium describe every page to screen readers, which slows it down, so that is off here.
# 720p asks less of the Pi 3 than 1080p. Set it after the desktop's own display setup.
wlr-randr --output HDMI-A-1 --mode 1280x720 || true
# The browser keeps running its first copy of the add-on's background script, even after an update. It saves a new one here.
rm -rf "$app/profile/Default/Service Worker"
exec chromium --ozone-platform=wayland --kiosk --noerrdialogs --no-first-run --hide-crash-restore-bubble \\
  --password-store=basic --disable-renderer-accessibility --autoplay-policy=no-user-gesture-required \\
  --load-extension="$app/youtube" --user-data-dir="$app/profile" "http://localhost:8090/tv"
EOF
cat > "$app/start.sh" <<EOF
#!/usr/bin/env bash
# Written by setup-tv.sh. Does nothing if the videos are already playing.
exec systemctl --user start bedroomtv-player
EOF
chmod +x "$app/player.sh" "$app/start.sh"

# The server is always on. The player only runs when you start it.
cat > "$HOME/.config/systemd/user/bedroomtv.service" <<EOF
[Unit]
Description=Bedroom TV pages and remote

[Service]
ExecStart=/usr/bin/python3 $app/server.py
Restart=always
# Keep the remote quick while the video works the Pi hard.
CPUWeight=1000
RestartSec=2

[Install]
WantedBy=default.target
EOF
cat > "$HOME/.config/systemd/user/bedroomtv-player.service" <<EOF
[Unit]
Description=Bedroom TV fullscreen player
Wants=bedroomtv.service
After=bedroomtv.service

[Service]
Environment=WAYLAND_DISPLAY=wayland-0
ExecStart=$app/player.sh
TimeoutStopSec=8
EOF
systemctl --user daemon-reload
systemctl --user enable bedroomtv
systemctl --user restart bedroomtv

# Let your own Tailscale devices reach the remote. Tailscale encrypts the connection.
if command -v tailscale >/dev/null; then
  sudo tailscale serve --bg --http=80 http://127.0.0.1:8090 >/dev/null
fi

# An icon on the Pi's desktop that starts the videos.
desktop="$HOME/Desktop"
mkdir -p "$desktop" "$HOME/.config/libfm"
cat > "$desktop/play-tv.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Play TV
Comment=Play the YouTube playlist fullscreen
Exec=$app/start.sh
Icon=video-display
Terminal=false
EOF
chmod +x "$desktop/play-tv.desktop"
# Open it straight away instead of asking what to do with the file.
libfm="$HOME/.config/libfm/libfm.conf"
[ -f "$libfm" ] || cp /etc/xdg/libfm/libfm.conf "$libfm" 2>/dev/null || printf '[config]\n' > "$libfm"
sed -i '/^quick_exec=/d; s/^\[config\]$/[config]\nquick_exec=1/' "$libfm"

sudo raspi-config nonint do_boot_behaviour B4   # start the desktop, logged in
sudo raspi-config nonint do_blanking 1          # 1 = never blank the screen

# Sound goes to the headphone jack by default. Turn the jack off so it goes to the TV.
sudo sed -i 's/^dtparam=audio=on/dtparam=audio=off/' /boot/firmware/config.txt

echo "Ready. Double-click Play TV on the Pi's desktop to start the videos."
echo "Remote for your phone, with Tailscale on: http://$(hostname)"
echo "Remote for guests on the same Wi-Fi: http://$(hostname).local:8080"
