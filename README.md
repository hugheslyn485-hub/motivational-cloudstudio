# Motivational CloudStudio — GitHub Actions edition

Creates a 64.496-second vertical TikTok-style montage of **real archival video**
featuring Ronald Reagan, Michelle Obama, Barack Obama and John F. Kennedy.
Speakers remain visible and their **original voices** are used. No AI voice clones,
no user-recorded media, no downloaded copyrighted commercial music.

> **Status**: The Python/FFmpeg compositor has been tested OFFLINE using synthetic
> footage. The GitHub networked retrieval + automatic fallback transcription
> have not been tested on a GitHub-hosted runner. This is a runnable project,
> **not** a finished video or a deployed GitHub repository.

## How it runs

1. The cloud job retrieves five archive recordings from Wikimedia Commons'
   [Imageinfo API](https://www.mediawiki.org/wiki/API:Imageinfo), checks the
   reported licence against the allowlist, and downloads a smaller transcode
   where available (otherwise uses the original).
2. It fetches authoritative English `.en.srt` timed text when available;
   the Reagan and Michelle Obama files lack English SRT on Commons, so it
   transcribes **only the chosen excerpts** using `faster-whisper` on CPU.
3. It cuts seven original audiovisual excerpts according to `plan.json`,
   preserves speech audio, crops to 9:16, burns short dynamic captions,
   mixes an **original synthesised** instrumental, and encodes H.264/AAC.
4. It checks the output duration, frame format, audio/video tracks, and full
   file decoding, then packages the MP4 and credits as an Actions artifact.
5. Optionally, `publish_release=true` also creates a GitHub prerelease. This
   makes a **public** URL if the repository is public. Default is OFF.

## GitHub setup (one-time authorisation required)

Because this ChatGPT session cannot log into your GitHub or create a repository,
the repository must first be created in an account you control, with these files
committed, **including** `.github/workflows/render.yml`. No personal token
should be copied into this repository.

The **first commit to `main` automatically triggers a render** (and later code/plan updates do likewise). To trigger another run manually, go to **Actions** →
**Render authentic-speaker motivational montage** → **Run workflow**.
Keep `publish_release=false` for the first test. Under that workflow run,
find the **Motivational_Edit_001** artifact. The artifact is a ZIP containing
`Motivational_Edit_001.mp4` plus rights and technical reports. With the optional
prerelease enabled, the MP4 is directly available as a release asset.

No scripts need to run on your Mac: GitHub does the download/render.
The workflow runs on the initial push to `main`, later source-code or plan changes,
and manual dispatch. It is **not** scheduled to regenerate the same material
repeatedly. After review, a schedule plus rotating plans could create distinct edits.

## Quality and rights safeguards

- The **original voices** are never replaced. The quote sources/timestamps
  are defined in `plan.json` and credited in output.
- The first scripted subtitle path checks an exact quote anchor. The ASR
  fallback logs a warning if a quote is not confidently detected. Speech
  recognition may make mistakes: **read and listen before publishing**.
- All output is labelled *technical validation only*, not final editorial approval.
  The editor uses centre-crop, not face tracking, so speaker placement could
  be imperfect. Quotes may begin/end mid-thought; adjust `plan.json` after review.
- The Reagan upload is labelled **CC BY 3.0** (attribution required), and the
  other files are described on Commons as **US public domain**. Rights in the
  UK and other countries may differ. The credits file documents sources/changes.
- A montage of someone else's speeches can be considered **unoriginal** by
  TikTok, even if legally licensed. Do not assume Creator Rewards eligibility.
- The speeches are historical and are not presented as endorsement of any
  creator, product, account or current campaign.

## Files

| File | Purpose |
|---|---|
| `.github/workflows/render.yml` | Cloud workflow, tests, artifacts, optional prerelease |
| `make_video.py` | Downloader, transcription fallback, subtitles, render and validation |
| `plan.json` | Source names, quotes, timestamps, reuse metadata |
| `requirements.txt` | CPU transcription engine for missing subtitle files |
| `tests/test_core.py` | Offline unit tests |

## Local technical test (optional, no external footage)

Requires Python 3.11 and FFmpeg compiled with libass:

```bash
python -m unittest discover -s tests -v
python make_video.py --self-test
```

The offline test creates **synthetic** footage and is intentionally named
`TECHNICAL_TEST_ONLY.mp4` so it cannot be mistaken for the real speaker edit.

## Known failure conditions

- A Wikimedia original, transcode or subtitle is unavailable (the API path falls
  back to the original when the requested transcode fails).
- GitHub blocks or rate-limits downloads, or the Commons API license changes.
- ASR dependencies or model download fail, or the provided quote no longer
  matches the source content.
- A source has changed enough for in/out points to miss the spoken line.

A failure is reported explicitly; the workflow will never publish a
synthetic preview as an authentic-speaker video.
