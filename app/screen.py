"""Small pictures of the TV, for the remote's live view and for the AI to look at."""
import io
import os
import subprocess
import threading
import time

WIDTH = 640
FRESH = 1.5  # seconds. Phones watching at the same time share a picture.

lock = threading.Lock()
last = {"time": 0, "picture": None}
player = None  # server.py puts a function here that asks the player for a picture
private = None  # and one here that says whether your own page may be on the TV, which nobody gets a picture of


def picture():
    """The TV right now as a JPEG of about 10 to 40 KB, or None."""
    with lock:
        if private and private():
            last.update(time=0, picture=None)
            return None
        if time.time() - last["time"] < FRESH:
            return last["picture"]
        # While a video plays, only the player's own picture will do: a screenshot makes the video skip.
        playing, made = player() if player else (False, None)
        if playing:
            last.update(time=time.time(), picture=made)
            return made
        from PIL import Image  # here so everything else works without it
        env = {"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}", "WAYLAND_DISPLAY": "wayland-0", **os.environ}
        try:
            # Shrinking it here is faster than letting grim do it.
            raw = subprocess.run(["grim", "-t", "ppm", "-"], capture_output=True, timeout=8, env=env).stdout
            image = Image.open(io.BytesIO(raw))
            image = image.resize((WIDTH, round(image.height * WIDTH / image.width)), Image.BILINEAR)
            made = io.BytesIO()
            image.save(made, "JPEG", quality=65)
        except (OSError, subprocess.TimeoutExpired):
            made = None
        if private and private():  # it opened meanwhile
            made = None
        last.update(time=time.time(), picture=made and made.getvalue())
        return last["picture"]
