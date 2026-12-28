"""Fresh requests for AI revision 8256be7. Keep separate from the tuning set.

Assign score.CASES = cases(score) before score.main in a separate process.
Run only with approval. Uses real Claude and YouTube, simulated playback.
"""


def cases(score):
    return [
        # Named recordings, dictation, and a queue-only request
        dict(ask="put on dreams by the cranberries", plays=True, first=r"(?=.*dreams)(?=.*cranberries)", atleast=3),
        dict(ask="play bad romance by lady gaga just the one song", plays=True,
             first=r"(?=.*bad romance)(?=.*lady gaga)", did=lambda d: len(d) == 1 and d[0][0] == "queue" and len(d[0][1]) == 1),
        dict(ask="play lose yourself by em and em", plays=True, first=r"(?=.*lose yourself)(?=.*eminem)"),
        dict(ask="queue up take five by dave brubeck without interrupting this",
             first=r"(?=.*take five)(?=.*brubeck)", did=lambda d: [a for a, _ in d] == ["add"]),
        # Discovery should leave the current video playing
        dict(ask="2016 cavaliers highlights", first=r"(?=.*(cavaliers|cavs|cleveland))(?=.*2016)", atleast=3),
        dict(ask="how can i fold a paper crane", first=r"(?=.*crane)(?=.*(paper|origami))", never=r"construction"),
        dict(ask="can i see some options for a long train ride through switzerland",
             first=r"(?=.*(swiss|switzerland))(?=.*(train|rail|express|cab ride))", look=True),
        dict(ask="instrumental jazz for reading on a rainy sunday", first=r"jazz", atleast=3, look=True),
        # Follow-ups on a different starting video
        dict(ask="what else has she sung", playing="Adele - Rolling in the Deep", first=r"adele",
             never=r"rolling in the deep|" + score.NOT_WANTED),
        dict(ask="switch to the acoustic version of this song", playing="Foo Fighters - Everlong",
             first=r"(?=.*everlong)(?=.*(acoustic|unplugged))", plays=True),
        dict(ask="show me a different recipe from the same chef", playing="Jamie Oliver - Homemade Pizza",
             first=r"jamie oliver", never=r"pizza", look=True),
        # Controls, a compound request, and answers without playback
        dict(ask="the doorbell rang pause this while i get it", did=[("pause", None)]),
        dict(ask="take me back to the previous video", did=[("previous", None)]),
        dict(ask="knock ten points off the sound level", did=[("volume", 60)]),
        dict(ask="pause this and set the sound to thirty percent",
             did=lambda d: len(d) == 2 and ("pause", None) in d and ("volume", 30) in d),
        dict(ask="bring back my saved kobe highlights playlist", did=[("playlist", score.KOBE)]),
        dict(ask="who is performing right now", playing="Tracy Chapman - Fast Car", did=[], says=r"tracy chapman"),
        dict(ask="what percentage is the sound set to right now", did=[], says=r"\b(seventy|70)\b"),
    ]
