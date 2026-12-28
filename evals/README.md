# Eval summaries

Each [full run with `--commit`](../README.md#how-good-are-the-picks) writes one JSON file named with the UTC finish time and short scorer revision.

- `date`, scorer `commit` and `model` identify the run. `ai_sha256` identifies the installed AI code independently, since the Pi can be ahead of GitHub.
- `passed` counts requests that passed the automatic checks out of `total`. The six LOOK cases still need human review. `failed` lists only the fixed prompts that failed.
- `median_seconds` and `slowest_seconds` measure individual requests. `elapsed_seconds` measures the run with requests in parallel.
- `claude_usd` estimates the cost from token counts and the journal's prices.

The 34 requests test the AI remote with simulated playback and no screenshot or real chat history. The scorer checks the ID sent to the player and rejects extra player actions. On versions that support suggestions, it also checks whether the request called for immediate playback or an offer. It does not grade the automatic greeting, live view or suggestions when the TV is off.

The commit IDs below are from before this repo's history starts, so they don't open here.

Keep searches, video data, replies and failure messages out of this folder.

The [December 27 baseline](2026-12-27T173303Z-5d0d8a4fa757.json) tested the installed AI matching GitHub revision `e6c39af`. For this run the 40-search allowance counted new searches since midnight Pacific, matching YouTube’s reset. The standard script counts the previous 24 hours. There were 11 new searches, 15 cache hits and no skipped cases.

The [second run](2026-12-27T173943Z-5d0d8a4fa757.json) used the same scorer, model, quota window and 34 requests with the candidate AI from `fb78d2b`. It made 8 new searches and reused 18. No cases were skipped. The third run includes the later change to highlight ranking.

The [third run](2026-12-27T184909Z-5d0d8a4fa757.json) tested `25ef9a0` with the same model, scorer, Pacific quota window and 34 requests. It made 13 new searches, reused 17 and skipped none. The short song queue, repeated recipe and team highlights cases passed. The misheard song request matched the right track but offered it instead of playing it.

The [fourth run](2026-12-27T185127Z-5d0d8a4fa757.json) tested `8256be7` with the same model and automatic checks. All 34 passed, including the direct play request with a misheard artist. The temporary scorer limit was 52 searches since midnight Pacific instead of 40. It used 9 new searches (41 total for the day) and 19 cache hits. Six subjective cases still need human judgment.

## First holdout

The [holdout run](2026-12-27T185323Z-d6bc53eed91b.json) passed 17 of 18 automatic checks. I committed the [new requests and expectations](../tests/holdout.py) before testing. The JSON commit identifies the holdout definitions (`d6bc53e`). The scorer was `5d0d8a4` and the AI was unchanged from run four (`8256be7`). This run allowed 20 new searches, used 11 and reused none. No cases were skipped. Three suggestions need subjective review. These are synthetic requests, not usage logs. Once used for tuning they are no longer unseen.

The [repeat run](2026-12-27T185548Z-ee9c0b688947.json) tested AI revision `ee9c0b6` on the same 18 cases using scorer `5d0d8a4` after adding a playback check for explicit version switches. All 18 passed the automatic checks. Three still need subjective review. It reused nine searches and made two new ones out of a temporary allowance of 20. This is a regression test. The first unseen score remains 17/18.
