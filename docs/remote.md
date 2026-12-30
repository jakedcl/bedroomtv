# The physical remote

A knob and a small screen on an ESP32-S3. This page has everything needed to put it back together if a wire comes loose, a part breaks or the whole thing is lost.

**Status on December 27, 2026:** the knob and the screen both work, on the second board. Everything runs from the kit's power supply module, with no computer.

## What it does

- **Turn the knob:** volume, clockwise is louder. **Press:** open the guide. **Twice:** next.
- **In the guide:** turn to move, and press to play what stands out. A page of your own opens as a grid of its pages: press one to open it, turn for the next, and press to go back to the grid. The guide pauses the video, and full screen plays it. It opens on what was playing, so a second press goes straight back to the same spot. Three presses do that from anywhere in the guide. Pressing an idea has the AI find a video and play it.
- **Hold the knob to talk to the AI:** the TV goes quiet and the screen says "Listening...". Talk into the headset plugged into the Pi, then let go. Your words show up on the TV as you talk, and say "close the prompt" or "never mind" to put the card away. It does what typing the same words on the phone would do, for up to 15 seconds of talking.
- **When the AI suggests something:** turn the knob to scroll the videos on the TV, and press to play the one that stands out. Press twice to put the card away. You can also hold and say "yes" or "no", or ask for something else. The knob goes back to the volume once something plays, or after 25 seconds without a touch.
- **The screen:** what the AI is doing ("Searching...", "Looking through"), then its answer. The rest of the time, what's playing and the volume. Long text slides by.
- **The BOOT button on the board** does the same as a press.
- **The board's own light** comes on during a press, and stays on while you talk. Three blinks mean the press didn't work.
- **Sleep:** it stays awake while the TV is on. It sleeps after 3 minutes with the TV off and no touch, and a turn or press wakes it. It also stays awake while its USB port is plugged into a computer.

## Parts

| Part | Notes |
|---|---|
| ESP32-S3 N16R8 board | 16 MB of storage, two USB-C ports (USB and COM), 22 pins a side |
| Rotary encoder module | Pins: GND, +, SW, DT, CLK |
| LCD1602 | The plain kind with 16 pins soldered on ("1602A V2.0" on the back), not the 4-pin I2C kind |
| 220 ohm resistor | For the screen's light. Stripes: red, red, black, black, brown |
| 2K ohm resistor, plus a 1K or a second 2K | For the screen's contrast. 2K stripes: red, black, black, brown, brown. 1K: brown, black, black, brown, brown |
| Breadboard | 63 rows, with red and blue lines |
| 13 pin-to-pin wires | 12 for the screen, 1 for ground |
| 7 socket-to-pin wires | 5 for the knob, 2 for the power module |
| Elegoo power supply module and its 9V plug | Powers everything |
| USB-A to USB-C cable | From the module to the ESP32 |
| USB-C cable for a computer | Only for loading the program. One that carries data, not only power |

Most of it is from an Elegoo starter kit.

The microphone is a Logitech H650e USB headset in any USB port on the Pi, not on the remote. Any USB microphone should work: the Pi uses the first one it finds.

## Wiring

**Turn off the power module and unplug USB before touching any wire.** Hold the breadboard with row 1 at the top. The ESP32-S3 covers rows 3 to 24, with its antenna at the top and its USB ports at the bottom. Only column a is free on its left side. The red and blue lines are the ones on the left.

![The wiring](remote/wiring.png)

### Power

| From | To |
|---|---|
| a24 (GND) | blue line |
| Power module, 5V pin nearest its switch | red line, last hole |
| Power module, the GND pin right below it | blue line, last hole |
| Power module, big USB socket | the ESP32's port marked USB, by cable |
| a23 (5Vin) | nothing |

![The two wires from the power module](remote/power.png)

- The module (Elegoo, from the kit) sits beside the breadboard, away from metal: it has pins underneath. Both wires are socket-to-pin.
- It takes 6.5 to 9V DC in its round jack. Its big USB socket only gives power out: never plug a charger or computer into it.
- Use the wall plug. A 9V battery would only last a few hours.
- A phone charger can power the ESP32 instead, if the module gets too hot or the remote keeps restarting.
- **5Vin stays empty while the module is in use.** The photos below are from before the module and still show a wire there.
- The module's switch turns the whole remote on and off.

### The IN-OUT pads

The two small pads marked IN-OUT, next to the board's RGB light, decide whether 5Vin gives out 5V. They come unjoined, so the screen gets no power from 5Vin and only flickers. 3.3V isn't enough for it.

- **To join them:** a dab of solder across the two pads, with USB unplugged.
- **Never hold metal or foil on them.** On Dec 27, 2026 that killed the first board: something shorted, and it has restarted in a loop ever since. The board in use now is the second one.
- **Without solder:** leave the wire out of 5Vin and feed the red line 5V from a separate supply, with its ground on the blue line. Never do both.

### Knob

| Knob | Goes to | ESP32-S3 pin | Wire color |
|---|---|---|---|
| CLK | a6 | 4 | teal |
| DT | a7 | 5 | yellow |
| SW | a8 | 6 | orange |
| + | a3 | 3V3 | blue |
| GND | blue line | GND | purple |

### Screen

It plugs straight into column j, screen facing up, with its body hanging off the right side. K is in row 40 and VSS in row 55. Each wire starts in any free hole of columns f to i in that pin's row.

| Screen pin | Its row | Goes to | ESP32-S3 pin | Wire color |
|---|---|---|---|---|
| K | 40 | a17 | 9 | blue |
| A | 41 | b30 | | black |
| D7 | 42 | a14 | 8 | red |
| D6 | 43 | a11 | 16 | red |
| D5 | 44 | a13 | 18 | black |
| D4 | 45 | a12 | 17 | white |
| D3, D2, D1, D0 | 46 to 49 | nothing | | |
| E | 50 | a10 | 15 | white |
| RW | 51 | blue line | | yellow |
| RS | 52 | a9 | 7 | red |
| V0 | 53 | b40 | | yellow |
| VDD | 54 | red line | | yellow |
| VSS | 55 | blue line | | blue |

### Resistors

Either way round.

| Resistor | From | To |
|---|---|---|
| 220 ohm | red line | a30 |
| 2K ohm | blue line | a37 |
| 1K or 2K ohm | b37 | a40 (or any free hole in row 40) |

The last two set the contrast together. 1K or 2K alone left bright boxes behind the letters, and 4K (2K + 2K) had none but looked a little pale. 3K (2K + 1K) is in between.

### Four that can break something

- **The knob's + goes to 3V3**, never the red line. The red line is 5V, too much for the ESP32-S3's pins.
- **RW goes to the blue line.** Otherwise the screen can send 5V into the ESP32-S3.
- **VDD goes to red and VSS to blue.** Swapped, they can kill the screen.
- **5Vin and GND never share a line.**

The pin numbers are at the top of [remote.ino](../remote/remote.ino). If a wire moves to another pin, change it there and load the program again.

### Photos

Everything from above:

![Everything from above](remote/photo-top.jpg)

The ESP32-S3's side:

![The wires at the ESP32-S3](remote/photo-esp32.jpg)

The screen's side, pin 1 (VSS) on the left and pin 16 (K) on the right:

![The wires at the screen](remote/photo-lcd.jpg)

## The program

On a new Mac, install the tools once. It was built with arduino-cli 1.6.0 and version 4.0.0 of the esp32 boards, and needs no extra libraries.

    brew install arduino-cli
    arduino-cli config init
    arduino-cli config add board_manager.additional_urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
    arduino-cli core update-index
    arduino-cli core install esp32:esp32@4.0.0

Move the ESP32's cable from the module to the Mac, then run these from the repo:

    python3 setup/remote.py load     # put the program on it
    python3 setup/remote.py          # give it the Wi-Fi password and its key
    python3 setup/remote.py forget   # turn it off, for example if it's lost

- Use the port marked USB for everything. The one marked COM has never lit up on either board.
- A new board may refuse `load` because of its factory demo. Hold BOOT, press RST, let go of BOOT, load, then press RST.
- The Wi-Fi setup also needs the Pi on, and `ssh bedroomtv` working as the [README](../README.md#log-in) says.
- The Wi-Fi password and the key stay on the board when a new program is loaded, so the Wi-Fi setup is only for a new board, a new Wi-Fi or a new key.
- It only joins 2.4 GHz Wi-Fi, the same one as the Pi.

## If something happens

| What happened | What to do |
|---|---|
| **A wire came loose** | Switch the module off, find the wire in the tables above, put it back. |
| **The remote is lost or stolen** | Run `python3 setup/remote.py forget` right away. The board holds the Wi-Fi password too, so change that if it was stolen. |
| **The ESP32-S3 broke** | Get another ESP32-S3 N16R8 with the same pin order, wire it the same way, then run `load` and the Wi-Fi setup. If its pins are in a different order, go by pin number, not by row. |
| **The knob or screen broke** | Swap in the same part, same wires. Nothing to load. |
| **The Pi was set up from scratch** | Run the Wi-Fi setup again, so the Pi and the board share a key. |
| **The Wi-Fi changed** | Run the Wi-Fi setup again. |
| **The Mac was lost** | Clone the repo, install the tools above. Loading works right away. The Wi-Fi setup needs a new SSH key on the Pi. |

### The screen

| What you see | Likely reason |
|---|---|
| Flickering or dark, no words | The red line has no 5V: the power module is off or unplugged, or one of its wires or VDD's is loose. |
| Words, but no light | The light: A, K or the 220 ohm resistor. |
| Lit, but no text or very faint | The contrast is too weak: V0's wire, or the resistors in rows 37 and 40 add up to too much. |
| Bright boxes behind the letters | The contrast is too strong: the resistors in rows 37 and 40 add up to too little. |
| A row of solid blocks | It has power but isn't getting the program's messages: RS, E or D4 to D7, or the program isn't loaded. |
| Only "?", "_" and arrows | It missed its startup message. The program resends it every 3 seconds, so it should fix itself. |
| Other strange letters | Two of D4 to D7 are swapped, or one is loose. |
| "Can't reach it" | It's on the Wi-Fi but can't find the Pi. |
| "No microphone" | The headset isn't plugged into the Pi. |
| "No sound from it" | Unplug the headset from the Pi and plug it back in. |
| "Didn't hear you" | It only heard silence. Check the headset's mute button and move the mic closer to your mouth. |
| "Can't listen yet" | The Cloudflare key is missing. Add it as the [README](../README.md#the-ai) says. |
| Stuck on "Connecting..." | It isn't on the Wi-Fi, or it has no key. Run the Wi-Fi setup. |

## How it talks to the TV

- Presses go to `POST /api/press` on the Pi, port 8080. The screen's words come from `GET /api/words`, a line that stays open.
- When that line opens after the remote was asleep or disconnected, the TV shows a short splash with what the knob does. Video keeps playing. To try it without the board, run `curl -s -X POST http://127.0.0.1:8090/api/splash -H 'Host: localhost' -H 'X-Bedroomtv: 1'`.

![What the TV shows when the knob connects](screenshots/knob-splash.jpg)
- Both need the remote's key, in `~/bedroomtv/remote.key` on the Pi. It can play, pause, pick a suggestion, skip, go back, change the volume, make the Pi listen for up to 15 seconds and do what it heard, and read those words. Nothing else.
- Holding the knob sends `talk`, letting go sends `talked`. The Pi records with `arecord`, makes it louder and sends it to Cloudflare to turn into words. While you talk, it also sends the recording so far about once a second to a faster model, for the words on the TV. Those run out after 780 seconds of sent sound a day (`LIVE_PER_DAY` in `app/ai.py`), and talking still works after that. The recording is never saved on the Pi. It only listens while the knob is held.
- The key and the Wi-Fi password are never in this repo.
