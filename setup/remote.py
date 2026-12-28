#!/usr/bin/env python3
"""Sets up the physical remote. Run it on the Mac with the ESP32-S3 plugged in.

    python3 setup/remote.py load     put the program on the board
    python3 setup/remote.py          give it the Wi-Fi password and its key
    python3 setup/remote.py forget   turn the remote off, for example if it's lost

The Wi-Fi password doesn't show while you type it. It goes to the board and nowhere else.
"""
import getpass
import glob
import os
from pathlib import Path
import select
import subprocess
import sys
import termios
import time

BOARD = "esp32:esp32:esp32s3:FlashSize=16M,PartitionScheme=app3M_fat9M_16MB"
SSH = ["ssh", "-o", "BatchMode=yes", "bedroomtv"]  # from ~/.ssh/config, see the README
MAKE_KEY = """python3 - <<'END'
import os, secrets
path = os.path.expanduser("~/bedroomtv/remote.key")
try:
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(secrets.token_urlsafe(32))
except FileExistsError:
    pass
print(open(path).read().strip())
END"""
ANSWERS = {
    "ready": "It works. Press BOOT on the board to play or pause the TV.",
    "wifi failed": "It couldn't join. Check the password and run this again.",
    "no such wifi": "It can't see that Wi-Fi. It only works with 2.4 GHz.",
    "no tv": "It's on the Wi-Fi but can't reach the TV. Is the Pi on, and on the same Wi-Fi?",
    "wrong key": "The TV didn't accept its key. Run this again.",
    "bad setup": "The board didn't get everything. Run this again.",
}


def on_pi(command):
    done = subprocess.run([*SSH, command], capture_output=True, text=True)
    if done.returncode:
        sys.exit("Couldn't reach the Pi. Is it on, and is Tailscale on?")
    return done.stdout.strip()


def find_board():
    ports = glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.wchusbserial*")
    if len(ports) != 1:
        sys.exit("Plug in the board first." if not ports else "Unplug the other USB boards first.")
    return ports[0]


class Board:
    def __init__(self, port):
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        mode = termios.tcgetattr(self.fd)
        mode[0] = mode[1] = mode[3] = 0
        mode[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        mode[4] = mode[5] = termios.B115200
        termios.tcsetattr(self.fd, termios.TCSANOW, mode)
        self.text = b""

    def send(self, *lines):
        os.write(self.fd, "".join(line + "\n" for line in lines).encode())

    def wait(self, answers, seconds):
        until = time.time() + seconds
        while time.time() < until:
            if select.select([self.fd], [], [], 0.2)[0]:
                self.text += os.read(self.fd, 1024)
            *lines, self.text = self.text.split(b"\n")
            for line in lines:
                if line.strip().decode(errors="replace") in answers:
                    return line.strip().decode()
        return None

    def hello(self):
        for _ in range(8):
            self.send("hello")
            if self.wait(["bedroomtv-remote"], 1):
                return
        sys.exit("The board isn't answering. Run: python3 setup/remote.py load")


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "setup"
    if action == "forget":
        on_pi("rm -f ~/bedroomtv/remote.key")
        print("The remote is off. Run this again without 'forget' to give it a new key.")
    elif action == "load":
        sketch = Path(__file__).resolve().parent.parent / "remote"
        sys.exit(subprocess.run(["arduino-cli", "compile", "--upload", "-b", BOARD, "-p", find_board(), str(sketch)]).returncode)
    elif action == "setup":
        board = Board(find_board())
        board.hello()
        key = on_pi(MAKE_KEY)
        wifi = on_pi("nmcli -g GENERAL.CONNECTION device show wlan0 | xargs -d '\\n' nmcli -g 802-11-wireless.ssid connection show")
        print(f"This puts the remote on {wifi}, the same Wi-Fi as the TV.")
        try:
            password = getpass.getpass(f"Password for {wifi} (nothing shows while you type): ")
        except KeyboardInterrupt:
            sys.exit("\nStopped. Nothing was changed.")
        print("Connecting. This can take 20 seconds.")
        board.send("setup", wifi, password, key)
        print(ANSWERS.get(board.wait(ANSWERS, 40), "The board didn't answer. Run this again."))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
