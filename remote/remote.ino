// The physical remote: an ESP32-S3 that sends its presses to the Pi over Wi-Fi.
// setup/remote.py loads this and gives it the Wi-Fi password and its key, which stay on the board.
#include <ESPmDNS.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <WiFi.h>
#include <driver/gpio.h>
#include <esp_sleep.h>

const int BUTTON = 0;  // the one marked BOOT
// The knob. Its + goes to 3V3, never to 5V.
const int CLK = 4, DT = 5, SW = 6;
const int NOTCH = 4;  // signal changes for each click you feel
// The screen, an LCD1602. Its RW goes to GND, so its 5V never reaches the board.
const int RS = 7, E = 15, D[] = {17, 18, 16, 8};
const int BACKLIGHT = 9;  // the LCD's K, so LOW is on
const unsigned long AGAIN = 350;  // ms to wait for another press
const unsigned long HOLD = 450;  // ms down before it's talking, not a press
const unsigned long NAP_AFTER = 3 * 60 * 1000UL;  // ms without a touch
const unsigned long SAME_ADDRESS = 6 * 3600 * 1000UL;  // ms the router surely keeps our address for us
const unsigned long WAKING = 10000;  // ms to wait for the Wi-Fi after a nap

volatile int turned = 0;
volatile int presses = 0;
volatile unsigned long pressedAt = 0;
const char *TV = "bedroomtv";
const int TV_PORT = 8080;

Preferences saved;
String key;
IPAddress tv;
bool named = false;  // on the network as bedroomtv-remote
unsigned long touched = 0, woke = 0;
bool talking = false;  // the knob is held and the Pi is listening

void IRAM_ATTR onTurn() {
  // Only a real step from one position to the next counts, so a shaky contact cancels out.
  static const int8_t step[] = {0, -1, 1, 0, 1, 0, 0, -1, -1, 0, 0, 1, 0, 1, -1, 0};
  static uint8_t was = 3;
  was = (was << 2 | digitalRead(CLK) << 1 | digitalRead(DT)) & 15;
  turned = turned - step[was];  // clockwise is up
}

void IRAM_ATTR onPress() {
  static unsigned long changed = 0;
  unsigned long now = millis();
  if (now - changed < 40) return;
  changed = now;
  if (digitalRead(SW) == LOW) {
    presses = presses + 1;
    pressedAt = now;
  }
}

void light(int level) { rgbLedWrite(RGB_BUILTIN, level, level, level); }

void blink(int times) {
  while (times--) {
    light(20);
    delay(80);
    light(0);
    delay(80);
  }
}

bool join(const String &name, const String &password) {
  WiFi.disconnect();
  WiFi.begin(name.c_str(), password.c_str());
  for (int i = 0; i < 80 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

bool findTV() {
  if (!named) named = MDNS.begin("bedroomtv-remote");
  IPAddress found = MDNS.queryHost(TV, 2000);
  if (found == IPAddress()) return false;
  tv = found;
  return true;
}

// Returns the server's answer, or below 0 if it couldn't be reached.
// The line stays open between presses, so a turn doesn't wait for a new one each time.
WiFiClient line;
HTTPClient http;
int press(const char *what, int steps = 0) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  static unsigned long used = 0;
  if (millis() - used > 30000) line.stop();  // the Pi hangs up after 60 seconds
  int code = -1;
  for (int tries = 0; tries < 2; tries++) {
    if (tv == IPAddress() && !findTV()) return -1;
    http.setReuse(true);
    http.setConnectTimeout(1500);
    http.setTimeout(4000);
    http.begin(line, tv.toString(), TV_PORT, "/api/press");
    http.addHeader("Content-Type", "application/json");
    http.addHeader("X-Bedroomtv", "1");
    http.addHeader("X-Remote-Key", key);
    code = http.POST(String("{\"press\":\"") + what + "\",\"steps\":" + steps + "}");
    if (code > 0) http.getString();  // so nothing is left over for the next answer
    http.end();
    if (code <= 0) line.stop();
    used = millis();
    // Only try again if it never got there, so one press can't count twice.
    if (code != HTTPC_ERROR_CONNECTION_REFUSED) break;
    tv = IPAddress();  // the Pi may have a new address
  }
  return code;
}

// The screen

void nibble(int bits) {
  for (int i = 0; i < 4; i++) digitalWrite(D[i], bits >> i & 1);
  delayMicroseconds(1);
  digitalWrite(E, HIGH);
  delayMicroseconds(1);
  digitalWrite(E, LOW);
  delayMicroseconds(50);
}

void lcd(int what, bool letter = false) {
  digitalWrite(RS, letter);
  delayMicroseconds(1);
  nibble(what >> 4);
  nibble(what & 15);
}

String shown[2];  // what is on the glass

void draw(int row, String text) {
  while (text.length() < 16) text += ' ';
  if (text == shown[row]) return;
  shown[row] = text;
  lcd(0x80 | row * 0x40);
  for (int i = 0; i < 16; i++) lcd(text[i], true);
}

// The LCD forgets all this if its power drops for a moment, so it's told again now and then.
unsigned long told = 0;

void tellScreen() {
  // Three of these get it listening whatever state it was in, then it's 4 wires from here.
  digitalWrite(RS, LOW);
  for (int i = 0; i < 3; i++) {
    nibble(3);
    delay(5);
  }
  nibble(2);
  lcd(0x28);  // two lines
  lcd(0x0C);  // on, no cursor
  lcd(0x06);  // left to right
  lcd(0x02);  // not shifted
  delay(2);
  shown[0] = shown[1] = "";
  told = millis();
}

void startScreen() {
  for (int pin : {RS, E, D[0], D[1], D[2], D[3]}) {
    digitalWrite(pin, LOW);
    pinMode(pin, OUTPUT);
  }
  delay(50);
  tellScreen();
  pinMode(BACKLIGHT, OUTPUT);
  digitalWrite(BACKLIGHT, LOW);
}

String says[2] = {"Bedroom TV", "Connecting..."};
unsigned long since[2];

void say(int row, const String &text) {
  if (text == says[row]) return;
  says[row] = text;
  since[row] = millis();
}

// Text that doesn't fit waits a moment, then slides by.
void showWords() {
  if (millis() - told > 3000) tellScreen();
  for (int row = 0; row < 2; row++) {
    const String &text = says[row];
    if (text.length() <= 16) {
      draw(row, text);
      continue;
    }
    String loop = text + "   ";
    long gone = millis() - since[row] - 1200;
    int from = gone < 0 ? 0 : gone / 350 % loop.length();
    draw(row, (loop + loop).substring(from, from + 16));
  }
}

WiFiClient words;  // the open line to the Pi
unsigned long heard = 0;

// The Pi sends "is the TV on, top line, bottom line" whenever something changes, and every 2 seconds.
void hearWords() {
  static unsigned long tried = 0;
  static String line;
  if (!key.length() || WiFi.status() != WL_CONNECTED) return;
  if (!words.connected() || millis() - heard > 8000) {
    if (tried && millis() - tried < 3000) return;
    words.stop();
    line = "";
    if ((tv != IPAddress() || findTV()) && words.connect(tv, TV_PORT, 1000)) {
      words.print("GET /api/words HTTP/1.0\r\nHost: " + tv.toString() + "\r\nX-Remote-Key: " + key + "\r\n\r\n");
      heard = millis();
    } else {
      tv = IPAddress();  // look for it again
      say(0, "Bedroom TV");
      say(1, "Can't reach it");
    }
    tried = millis();
    return;
  }
  while (words.available()) {
    char c = words.read();
    if (c != '\n') {
      if (line.length() < 300) line += c;
      continue;
    }
    int a = line.indexOf('\t'), b = line.indexOf('\t', a + 1);
    if (a == 1 && b > 0) {  // the headers have no tabs
      heard = millis();
      if (line[0] == '1') touched = heard;  // stay up while the TV is on
      say(0, line.substring(2, b));
      say(1, line.substring(b + 1));
    }
    line = "";
  }
}

HWCDC usb;  // the port marked USB. Serial is the one marked COM.

String readLine(Stream &mac) {
  String text = mac.readStringUntil('\n');
  text.trim();
  return text;
}

int send(const char *what, int steps = 0) {
  touched = millis();
  light(20);
  unsigned long began = millis();
  int code = press(what, steps);
  light(0);
  Serial.printf("%s %d: %d in %lu ms\n", what, steps, code, millis() - began);
  if (code != 200) blink(3);
  return code;
}

// Held down, the Pi listens. The light stays on until you let go.
void keepTalking() {
  static unsigned long up = 0;
  touched = millis();
  noInterrupts();
  turned = presses = 0;
  interrupts();
  if (digitalRead(SW) == LOW) {
    up = 0;
  } else if (!up) {
    up = millis();
  } else if (millis() - up > 60) {  // really let go, not a shaky contact
    up = 0;
    talking = false;
    for (int tries = 0; tries < 3 && send("talked") != 200; tries++);
  }
}

void readKnob() {
  if (talking) return keepTalking();
  // Turns made while the last one was on its way go together.
  noInterrupts();
  int steps = turned / NOTCH;
  turned = turned - steps * NOTCH;
  interrupts();
  if (steps) send("turn", steps);

  bool down = digitalRead(SW) == LOW;
  if (down && presses == 1 && millis() - pressedAt > HOLD) {
    presses = 0;
    talking = send("talk") == 200;
    if (talking) light(20);
    return;
  }
  noInterrupts();
  int count = presses && !down && millis() - pressedAt > AGAIN ? presses : 0;
  if (count) presses = 0;
  interrupts();
  if (count) send(count == 1 ? "playpause" : count == 2 ? "next" : "previous");
}

void watchKnob() {
  attachInterrupt(CLK, onTurn, CHANGE);
  attachInterrupt(DT, onTurn, CHANGE);
  attachInterrupt(SW, onPress, CHANGE);
}

void connect() {
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // answer right away
  WiFi.setAutoReconnect(true);
}

// Wi-Fi off and the chip asleep until the knob or BOOT moves. Everything in memory stays.
void nap() {
  uint8_t router[6] = {0};
  int channel = WiFi.status() == WL_CONNECTED ? WiFi.channel() : 0;
  if (channel) memcpy(router, WiFi.BSSID(), 6);
  IPAddress address = WiFi.localIP(), gateway = WiFi.gatewayIP(), mask = WiFi.subnetMask(), names = WiFi.dnsIP();
  words.stop();
  line.stop();
  if (named) MDNS.end();
  named = false;
  WiFi.mode(WIFI_OFF);
  draw(0, "");
  draw(1, "");
  digitalWrite(BACKLIGHT, HIGH);
  for (int pin : {RS, E, D[0], D[1], D[2], D[3], BACKLIGHT}) gpio_sleep_sel_dis((gpio_num_t)pin);
  light(0);
  Serial.flush();
  unsigned long slept = millis();

  const int pins[] = {CLK, DT, SW, BUTTON};
  for (int pin : {CLK, DT, SW}) detachInterrupt(pin);
  for (int pin : pins) {
    gpio_sleep_sel_dis((gpio_num_t)pin);  // keep the pull-ups on
    gpio_wakeup_enable((gpio_num_t)pin, digitalRead(pin) ? GPIO_INTR_LOW_LEVEL : GPIO_INTR_HIGH_LEVEL);
  }
  esp_sleep_enable_gpio_wakeup();
  esp_light_sleep_start();
  for (int pin : pins) {
    gpio_wakeup_disable((gpio_num_t)pin);
    gpio_set_intr_type((gpio_num_t)pin, GPIO_INTR_DISABLE);
  }
  onTurn();  // the move that woke it counts too
  onPress();
  watchKnob();

  woke = touched = millis();
  startScreen();
  showWords();
  connect();
  String name = saved.getString("name", ""), password = saved.getString("password", "");
  // The same router and address again skip the search and the wait for a new address.
  if (channel && woke - slept < SAME_ADDRESS) WiFi.config(address, gateway, mask, names);
  if (channel) WiFi.begin(name.c_str(), password.c_str(), channel, router);
  for (int i = 0; channel && i < 300 && WiFi.status() != WL_CONNECTED; i++) delay(10);
  if (WiFi.status() != WL_CONNECTED) {
    WiFi.disconnect();
    WiFi.config(IPAddress(), IPAddress(), IPAddress());  // ask for a new address
    WiFi.begin(name.c_str(), password.c_str());
  }
}

// The Mac sends "setup", then the Wi-Fi name, its password and the key, a line each.
void listenTo(Stream &mac) {
  if (!mac.available()) return;
  touched = millis();
  String asked = readLine(mac);
  if (asked == "hello") {
    mac.println("bedroomtv-remote");
  } else if (asked == "setup") {
    mac.setTimeout(5000);
    String name = mac.readStringUntil('\n');
    String password = mac.readStringUntil('\n');
    String newKey = readLine(mac);
    mac.setTimeout(1000);
    if (!name.length() || !newKey.length()) return mac.println("bad setup"), void();
    if (!join(name, password)) {
      mac.println(WiFi.status() == WL_NO_SSID_AVAIL ? "no such wifi" : "wifi failed");
      return;
    }
    saved.putString("name", name);
    saved.putString("password", password);
    saved.putString("key", newKey);
    key = newKey;
    tv = IPAddress();
    int code = press("check");
    mac.println(code == 200 ? "ready" : code == 401 ? "wrong key" : "no tv");
    if (code == 200) blink(2);
  }
}

void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(115200);
  usb.setRxBufferSize(1024);
  usb.begin();
  pinMode(BUTTON, INPUT_PULLUP);
  for (int pin : {CLK, DT, SW}) pinMode(pin, INPUT_PULLUP);
  watchKnob();
  light(0);
  startScreen();
  showWords();
  saved.begin("remote");
  key = saved.getString("key", "");
  WiFi.persistent(false);
  connect();
  if (key.length()) WiFi.begin(saved.getString("name", "").c_str(), saved.getString("password", "").c_str());
}

void loop() {
  static bool down = false;
  static unsigned long changed = 0;
  listenTo(Serial);
  listenTo(usb);
  showWords();
  // Hold on to turns and presses until the Wi-Fi is back.
  if (woke && WiFi.status() != WL_CONNECTED && millis() - woke < WAKING) return delay(5);
  readKnob();
  bool now = digitalRead(BUTTON) == LOW;
  if (now != down && millis() - changed > 30) {
    down = now;
    changed = millis();
    if (down) send("playpause");
  }
  hearWords();
  // On a Mac's USB port it stays awake, so new programs can be loaded.
  if (key.length() && !down && !presses && millis() - touched > NAP_AFTER && !HWCDC::isPlugged()) nap();
  delay(5);
}
