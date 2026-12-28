#!/usr/bin/env bash
# Run on the Mac after writing the card, before its first boot.
# Asks for the Pi's login and Wi-Fi passwords and puts only scrambled versions on the card.
set -euo pipefail

boot=${BOOT:-/Volumes/bootfs}
name=${PI_USER:-pi}
key=$(cat "${PI_KEY:-$HOME/.ssh/id_ed25519.pub}")
read -rp "Wi-Fi name: " ssid
[[ -n "$ssid" && "$ssid" != *[\"\\]* ]] || { echo "Type the Wi-Fi name. Quotes and backslashes don't work here." >&2; exit 1; }

grep -q '^#cloud-config' "$boot/user-data" 2>/dev/null || { echo "Card not found at $boot. Unplug it and plug it back in." >&2; exit 1; }

ask() { # ask VARIABLE "Prompt" MINIMUM_LENGTH
  local a b
  while :; do
    read -rsp "$2: " a; echo
    read -rsp "Same again: " b; echo
    if [ "$a" != "$b" ]; then echo "Those didn't match."
    elif [ ${#a} -lt "$3" ]; then echo "Use at least $3 characters."
    else printf -v "$1" %s "$a"; return; fi
  done
}

ask login "New password for $name on the Pi" 8
ask wifi "Wi-Fi password" 8

hash=$(printf '%s\n' "$login" | openssl passwd -6 -stdin)
[[ "$hash" == '$6$'* ]] || { echo "Couldn't scramble the login password." >&2; exit 1; }

psk=$(printf '%s' "$wifi" | SSID="$ssid" python3 -c 'import hashlib,os,sys; print(hashlib.pbkdf2_hmac("sha1", sys.stdin.buffer.read(), os.environb[b"SSID"], 4096, 32).hex())')
[ ${#psk} -eq 64 ] || { echo "Couldn't scramble the Wi-Fi password." >&2; exit 1; }
networks="        \"$ssid\":
          password: \"$psk\"
"

cat > "$boot/user-data" <<EOF
#cloud-config
hostname: bedroomtv
manage_etc_hosts: true
timezone: ${PI_TIMEZONE:-America/New_York}
keyboard:
  model: pc105
  layout: us
users:
- name: $name
  groups: users,adm,dialout,audio,netdev,video,plugdev,cdrom,games,input,gpio,spi,i2c,render,sudo
  shell: /bin/bash
  lock_passwd: false
  passwd: '$hash'
  sudo: ALL=(ALL) NOPASSWD:ALL
  ssh_authorized_keys:
  - $key
ssh_pwauth: false
runcmd:
- [ raspi-config, nonint, do_wifi_country, US ]
- [ systemctl, enable, --now, ssh ]
EOF

cat > "$boot/network-config" <<EOF
network:
  version: 2
  ethernets:
    eth0:
      dhcp4: true
      optional: true
  wifis:
    wlan0:
      dhcp4: true
      optional: true
      regulatory-domain: US
      access-points:
$networks
EOF

if ! grep -q ieee80211_regdom "$boot/cmdline.txt"; then
  line=$(tr -d '\n' < "$boot/cmdline.txt")
  printf '%s cfg80211.ieee80211_regdom=US\n' "$line" > "$boot/cmdline.txt"
fi

sync
echo "Done. The card is ready to eject."
