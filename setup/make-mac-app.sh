#!/usr/bin/env bash
# Run on the Mac. Puts a "Bedroom TV" app on the desktop that opens the Pi's screen.
# Needs TigerVNC (brew install --cask tigervnc) and Tailscale.
#
# To skip typing the Pi password, save it in the Mac's Keychain once (it asks for it):
#   security add-generic-password -U -a YOUR_PI_USER -s bedroomtv -w
# Then run this with your user name on the Pi: bash setup/make-mac-app.sh YOUR_PI_USER
set -euo pipefail

user=${1:?Give your user name on the Pi}
[[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "That isn't a user name." >&2; exit 1; }

app="$HOME/Desktop/Bedroom TV.app"
sed "s/PI_USER/$user/g" <<'EOF' | osacompile -o "$app" -
set viewer to "/Applications/TigerVNC.app/Contents/MacOS/vncviewer"
try
	do shell script "/usr/bin/nc -z -G 6 bedroomtv 5900"
on error
	display alert "Can't reach the Pi" message "Check that Tailscale is on, and that the Pi has power and Wi-Fi."
	return
end try
-- Shared: don't disconnect a TigerVNC window that's already open.
-- TigerVNC reads the sign-in from these two variables. Without a saved password, it asks.
do shell script "p=$(/usr/bin/security find-generic-password -a PI_USER -s bedroomtv -w 2>/dev/null) && export VNC_USERNAME=PI_USER VNC_PASSWORD=\"$p\"; " & quoted form of viewer & " -Shared=1 bedroomtv >/dev/null 2>&1 &"
EOF
echo "Made $app"
