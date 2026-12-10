---
name: explainer-video
description: Create narrated animated explainer, walkthrough, or demo videos with Manim and Azure AI Speech. Use for explanations of banking transaction processing, architecture, designs, prototypes, or results; requests for a Manim video; and narrated explanations of how something works. Includes a fictional banking transfer example covering idempotency, atomic ledger posting, and safe retries.
---

# Narrated explainer videos for GitHub Copilot

Write short narration segments, draw their mechanisms in Manim, and time
animation beats to Azure AI Speech clips. Deliver an MP4 with embedded audio.
Use the bundled `scripts` and `examples` relative to this skill directory,
not relative to an assumed repository root. Do not require Claude commands,
hooks, a marketplace, or other plugins.

## 1. Establish the story and boundaries

Ask where video source scripts should live unless the user already specified
it. Keeping source scripts in a repository is the user's choice; generated
artifacts must stay outside repositories.
Read the sources being explained. Separate measured facts from illustrative
assumptions; never invent metrics, benchmarks, customer results, or regulatory
claims. Every number shown on screen needs a source: show a short footnote
with `cite()` where the claim is spoken, or label the value as illustrative
or fictional. If no source supports a number, drop it or ask the user.
Choose three to five mechanisms that can be drawn.

For a banking demo, start with `examples/banking-transfer`. It explains a
fictional same-bank transfer, a lost response, and a retry with the same
idempotency key. It is not a real bank integration or a complete payment
processor. Real customer names, account numbers, balances, transaction IDs,
credentials, or confidential bank architecture must not be used.

The example's amounts are illustrative. Distinguish a database commit from
interbank clearing and settlement. Explain that idempotency depends on the
key scope, request matching, concurrency control, atomic recording, and
retention window, not on a magic "exactly once" network guarantee.

## 2. Prepare the project

The runtime requires Python 3.11-3.13, uv, Manim, ffmpeg, and ffprobe. Run:

```powershell
uv run python "<skill-dir>\scripts\video.py" check "<topic>"
```

The check installs nothing. Report missing prerequisites and ask before
installing system packages. LaTeX is optional; use `Text` rather than
`MathTex`, `Integer`, or `DecimalNumber` to avoid it.

On Windows, WinGet's `Gyan.FFmpeg` package supplies both `ffmpeg` and
`ffprobe`. After getting approval to install, run:

```powershell
winget install --id Gyan.FFmpeg --exact --source winget
```

Open a new terminal afterward so it picks up the updated PATH. If Copilot
still cannot find the tools, restart its hosting app or CLI session, then
verify both commands and rerun the prerequisite check:

```powershell
ffmpeg -version
ffprobe -version
uv run python "<skill-dir>\scripts\video.py" check "<topic>"
```

Copy the example to the selected topic folder. If it is outside the skill,
copy `scripts/explainer_kit.py` and `scripts/azure_narration.py` beside its
`scenes.py`. Use the skill package's Manim environment rather than adding
dependencies to the application being explained. In another working directory,
invoke that environment's Python explicitly and pass absolute script/topic
paths. Ignore `.env` and `.venv/` if used.
Do not overwrite existing user files without checking them first.

`video.py` stores generated files in a per-user workspace, not beside the
sources. The default root is `%LOCALAPPDATA%\andrejky-agent-kit\explainer-video`
on Windows, `~/Library/Application Support/andrejky-agent-kit/explainer-video`
on macOS, and `$XDG_DATA_HOME/andrejky-agent-kit/explainer-video` on Linux
(default `~/.local/share`). Each topic has a name plus a hash of its absolute
source path. `check` and `build` print the resolved workspace.

Audio, Manim media/caches, logs, temporary files, review images, manifests,
and final MP4s all belong in that workspace. An optional `EXPLAINER_WORK_ROOT`
must be absolute and outside Git repositories and the source directory;
the tool rejects unsafe locations rather than relying on `.gitignore`.
Use `video.py build`, not a direct `manim` invocation that bypasses this
layout. Render subprocesses disable bytecode writes and run in the external
workspace. Resolve source-relative assets using `Path(__file__).parent`.
Do not migrate or remove old artifacts without checking with the user.

Each project has:

```text
<topic>/
  script.py          SEGMENTS and voice configuration
  scenes.py          Narrated scenes and their ORDER
  explainer_kit.py   needed when outside the bundled example location
  azure_narration.py needed when outside the bundled example location
```

## 3. Write the narration

```python
SEGMENTS = {
    "intro": "A transfer response can be lost after the bank commits the transfer.",
    "retry": "The client retries with the same idempotency key. The bank returns the recorded result instead of moving the money again.",
}
VOICE_NAME = "en-US-Andrew:DragonHDLatestNeural"
LANGUAGE = "en-US"
SPEECH_RATE = "0%"
```

Write narration the way a person would explain it out loud. Avoid LLM tics
such as "it isn't X, it's Y" contrast framing, rhetorical
"Here's the thing" setups, and triplet lists added for rhythm. State the
point directly.

`video.py check` lists `STYLE:` notes for phrasing that tends to sound
machine-written: contrast framing ("isn't X, it's Y", "not just X",
"X, not Y", "not X, but Y", "instead of"), staged run-ups, repeated
dramatic fragments, inflated words, dashes, and more than 28 words spoken
without a pause. A sentence end, a `[0.3]` pause, or (by default) `;`
resets that count. Every `build`, including `--only`, prints the same notes
before rendering. They are advisory:
reword the sentence, or keep it when the contrast corrects a misconception
the viewer is likely to hold. If prerequisites are missing or `script.py`
fails to load, `check` reports the style check as skipped.

The check is a cheap first pass; it cannot judge forced triads, unsourced
"research shows" claims, or rhetorical questions without false alarms.
After drafting, also review the narration with the
[Humanizer](https://github.com/blader/humanizer) skill (MIT license; it
catalogs Wikipedia's "Signs of AI writing") if it is installed, for example
"humanize the SEGMENTS text in `<topic>/script.py`". Ask it to keep every
claim and segment key, and keep TTS spellings such as "A I". If it is not
installed, ask the user before installing it, or do the same review by
rereading each segment against that list.

Use one idea per sentence and two to five sentences per segment. Aim for
8-25 seconds per clip. Spell out words and numbers that TTS might mangle:
"one hundred dollars", "A P I", "idempotency key". Use plain narration text,
not SSML; the kit escapes it safely and constructs SSML.

Add a pause with bracketed seconds, for example `"The app sees a timeout.
[0.4] A timeout does not tell us..."` (up to 5 seconds). Neural voices
barely pause at `;` and often run a question straight into its answer, so
the kit reads `;` as a sentence end plus 0.35 seconds and adds 0.4 seconds
after a `?` that is followed by more text, unless you write an explicit
pause there. Tune or disable these with `PAUSES = {";": 0.35, "?": 0.4}`
(0 to 2 seconds; 0 turns one off). Changing pauses regenerates the
affected clips.

The default voice is `en-US-Andrew:DragonHDLatestNeural` (Andrew HD). Prefer
HD (`DragonHD`) voices for natural cadence; standard neural voices such as
`en-US-JennyNeural` can sound robotic. Any HD or standard voice short name from
the Speech resource's voice list works, provided the resource's region supports
it. `SPEECH_RATE` is a
percentage from `-50%` to `100%`. Azure synthesizes clips independently;
do not assume cross-clip context or claim ElevenLabs-style neighboring-text
support. Listen for consistency at clip boundaries if audio playback is
available.

## 4. Draw the mechanism

Use a dark background, thin colored outlines with faint fills, sparse text,
and motion that explains causality. Use one color per concept throughout.
Keep captions distinct from the narration, font sizes at least 20 at 1080p,
and objects at least 0.4 scene units inside the frame edges.

```python
Narrated.narration = Narration.beside(__file__)
ORDER = ["S1Problem"]

class S1Problem(Narrated):
    chapter = "The problem"

    def construct(self):
        self.say("intro")
        title = self.heading("One transfer, one posting")
        self.play(self.type_in(title))
        self.at("can be lost")
        self.play(self.reveal(chip("Lost reply", C_BAD)))
        self.done()
        self.clear_all()
```

`say` starts a clip, `at(phrase)` waits until the narrator starts saying
that phrase, and `done` holds half a second past the clip's end. End one
segment before starting the next. Use one scene per section; set `ORDER`
to the exact rendering and joining order.

`heading` returns a left-aligned title in the top-left corner. If the scene
sets `chapter` (or you pass `chapter=`), an accent bar and uppercase chapter
tag sit above it. Animate it with `self.play(self.type_in(title))`, which
slides in the tag and types the title with a block cursor; avoid
`Write(title)`, which gives the stroke-drawing look of stock Manim videos.
Use `self.reveal(mob)` (a short fade-up) for callouts.

### Syncing visuals to narration

Cue each visual to the words that introduce it instead of guessing waits.
`self.at("the response")` blocks until 0.1 seconds before those words are
spoken in the current clip. Phrases match a few consecutive whole spoken
words, ignoring case and punctuation: "login" does not match "log in".
Hyphens and dashes separate words ("log-in" and "log in" are the same cue),
while apostrophes and digit separators do not ("don't" matches "dont",
"10,000" matches "10000"). An acronym also matches its letters spelled out,
so "API" matches "A.P.I." and "A P I". Pick words that are distinctive within
the clip, and call cues in narration order: each `at()` searches forward
from the previous cue, so a phrase that was already passed, or that is not
in the clip, raises an error naming the segment and word position.
Avoid cueing a clip's first few words; the title animation usually takes
longer than that. `until(frac)` (a fraction of the clip) still works for
beats that are not tied to a word.

Word timings come from Azure Speech word boundaries, stored with each
cached clip in CLI mode. They are checked against the script when cached
and when read: a boundary that covers several words is split across its
duration, and a known SDK artifact after inline breaks (an extra event
holding the rest of the sentence) is dropped. If the timings still do not
cover the script exactly, generation prints a warning and that clip's cues
use estimates. Silent previews and key mode estimate timings from word
length and explicit pauses, so cues are approximate until a CLI-mode
narrated build. Clips cached before word timings were added are
regenerated once.

For a sourced claim, cue the footnote where the claim starts:

```python
self.at("In one study")
self.cite(T("Source: <publication>, <year>", 18, color=DIM).to_edge(DOWN))
```

Start speaking promptly on each slide; a short title typing beat is fine.
Use `self.wait()` before `say()` only for a deliberate silent title or
transition card.

### Pacing warnings

The kit records pacing warnings while rendering and `video.py build` prints
them after the build. Respond to each one rather than ignoring it:

- **Visual cued to a phrase is late**: earlier animations on the slide run
  long. Shorten their `run_time`, cue them later, or move the cue to later
  words.
- **Source footnote appears long after the last cue**: call `at()` with the
  phrase where the sourced claim starts, then `cite()`.
- **Visuals before narration starts**: the slide sits silent for over two
  seconds. Call `say()` earlier, or keep the silence only if it is a
  deliberate transition.
- **Slide cleared before its narration ends**: call `done()` before
  `clear_all()`, or the next slide's visuals would play over this clip.
- **Animation overruns narration**: cut animation or lengthen the narration.
- **Narration has no valid word timings; cues use estimates**: a narrated
  build fell back to estimated cue times for that clip. In key mode this is
  expected for every clip. In CLI mode, rebuild with `--force` to regenerate
  speech, and check the frames around that clip's cues if it persists.

### Build manifest

Each build writes `<external-workspace>/out/build-<resolution>.json`. Times
are seconds; `video_*` fields are positions in the joined video, and the
others are relative to the scene or clip named below.

```json
{
  "output": "banking-transfer-480p15-silent.mp4", "resolution": "480p15",
  "silent": true, "duration": 137.6, "order": ["S1UncertainOutcome", "..."],
  "scene_starts": {"S1UncertainOutcome": 0.0, "S2AtomicTransfer": 32.467},
  "timings": {"S1UncertainOutcome": [{
    "key": "lost_response", "start": 15.4, "seconds": 16.0, "video_start": 15.4,
    "estimated": true, "words_estimated": true,
    "cues": [{"phrase": "the response", "offset": 2.617, "fired": 18.467,
              "lag": 0.45, "video_spoken": 18.017, "video_fired": 18.467}],
    "warnings": []
  }]}
}
```

- `scene_starts`: where each scene begins in the joined video. Add it to
  any scene-relative time, including the `@<seconds>` in pacing warnings.
- Each `timings[scene]` entry is one `say()` segment: `start` (scene
  time), `seconds` (clip length), and `video_start`. `estimated` means the
  clip length is estimated (silent preview); `words_estimated` means its word
  and cue times are estimated (silent preview or key mode).
- Each `cues` entry is one `at()` call: `offset` is when the narrator starts
  the phrase, relative to the clip; `fired` is the scene time `at()`
  returned, which is when the cued visual starts if its animation follows
  immediately; `video_spoken` and `video_fired` are the same two moments
  in the joined video. `lag` is `fired` minus spoken time: about `-0.1` (the
  default lead) when on time, positive when `at()` returned after the words
  started.
- `cues` is `null` (not recorded, unlike `[]` for none) when a topic uses
  an older copied `explainer_kit.py`; the build prints a warning to copy
  the current helpers again.
- `warnings` (when present) lists that segment's pacing warnings.

Per-word times are not copied into the manifest. Narrated builds already
write `.srt` captions this way (see Captions in section 6); for other
word-level work, rebuild the times from the same narration the build used
and add each segment's `video_start`:

```python
import json, sys
from pathlib import Path
sys.path.insert(0, r"<skill-dir>\scripts")  # or the topic folder, if the helpers are copied there
from azure_narration import Narration

topic = Path(r"<topic>")
manifest = json.loads(Path(r"<external-workspace>\out\build-1080p60.json").read_text(encoding="utf-8"))
narration = Narration(topic, silent=manifest["silent"])
for scene in manifest["order"]:
    for event in manifest["timings"][scene]:
        words, measured = narration.timed_words(event["key"])
        for token, seconds in words:
            print(f"{event['video_start'] + seconds:8.3f} {token}")
```

`timed_words` returns case-folded tokens (punctuation removed) in spoken
order, so take display text from `script.py`. For a narrated build, run
this with the same `script.py`, `.env` settings,
and audio cache as that build; if the narration was regenerated or its
settings changed since, rebuild first so the word offsets match the audio.

Use the manifest in review: list every cue with its lag, jump the player
to a `video_spoken` time to check a beat, and extract stills just after
cues fire to give a judge panel the moment each visual lands:

```powershell
$ws = "<external-workspace>"
$m = Get-Content "$ws\out\build-480p15.json" -Raw | ConvertFrom-Json
$cues = foreach ($s in $m.order) { foreach ($e in $m.timings.$s) { foreach ($c in $e.cues) { $c } } }
$cues | Format-Table video_spoken, lag, phrase
New-Item -ItemType Directory -Force "$ws\review" | Out-Null
$i = 0
foreach ($c in $cues) {
  $i++
  ffmpeg -y -loglevel error -ss ($c.video_fired + 1) -i "$ws\out\$($m.output)" -frames:v 1 ("$ws\review\cue{0:D2}.png" -f $i)
}
```

Silent previews estimate every time, so treat cue times from them as
approximate; re-check lag after a CLI-mode narrated build.

Review frames with a contact sheet, for example:

```powershell
ffmpeg -i out.mp4 -vf "fps=1/5,scale=427:-1,tile=4x4" sheet%02d.png
```

Helpers include `T`, `M`, `L`, `box`, `chip`, `edge`, `flow`, `database`, `device`,
`stat`, `lit`, `heading`, `type_in`, and `reveal`. `T` accepts `font=` to
override the body `FONT`; `DISPLAY` is the heading font and `ACCENT` the
heading accent color. Use `L` for single-line labels placed inside
shapes: it reserves a fixed ascender-to-descender line box, so labels with
and without descenders (g, y, p) share a height and baseline. Use `T` for
free text and multi-line text. `box` and `chip` already use `L`. A `box`'s
first member is its outline and its
second is its label. Use `lit` to dim or restore it; `set_opacity(1)` would
make a faint fill solid. Dash individual paths, not a whole `VGroup`.

The default theme uses Inter and Manim's built-in colors, which work on any
platform. For the brighter `vivid` theme, opt in right after the import and
before building any mobjects:

```python
from explainer_kit import *
use_theme("vivid")
```

This switches `FG`, `DIM`, `C1`-`C5` (light blue, teal, green, yellow,
orange), `C_STORE`, `C_BAD`, `ACCENT` (teal), and the fonts to Windows 11
system fonts (Segoe UI Variable, Cascadia Mono). It
updates both the kit and the calling module, so names imported with `*`
pick it up. The `VIVID_*` palette constants (purple, light purple, magenta,
light magenta, orange, green, yellow, teal, deep teal, light blue, grey) are
always available for extra accents.

For the banking example, animate the request moving to the bank, show the
balanced posting in a single atomic boundary, lose the response, then show
the same key returning the saved result without another posting.

## 5. Preview without cloud calls

```powershell
uv run python "<skill-dir>\scripts\video.py" build "<topic>" --quality low --silent
uv run python "<skill-dir>\scripts\video.py" review "<topic>" --quality low
```

`--silent` is deliberate, uses estimated timings, and ignores cached audio.
Read every `<external-workspace>/review/<Scene>.png`. Fix overlap, tiny labels, off-frame elements,
unintended filled boxes, and objects left behind from earlier beats. Contact
sheets are samples, not proof that every frame is correct. Extract additional
frames around transitions when needed.

For key or complex visuals (the core mechanism, dense diagrams, data
slides), run a small judge panel: give two or three reviewer sub-agents the
rendered stills plus the narration for that slide, each with a different
focus (for example clarity for a newcomer, accuracy against the sources,
and visual polish). Ask for concrete defects, not general praise, and fix
issues that more than one reviewer raises or that affect accuracy. Reviewers
see stills only; check motion and timing yourself.

### Fast iteration with `--only`

After one full build, re-render just the scenes you changed:

```powershell
uv run python "<skill-dir>\scripts\video.py" build "<topic>" --quality low --silent --only S2AtomicTransfer,S3SafeRetry
```

Other scenes reuse their last render at the same quality and in the same
silent or narrated mode, and the final video and build manifest are rebuilt
from the mix (the manifest's `reused` list names them). The build stops
before rendering if a reused scene has no matching render, its video was
replaced, or the narration it was timed against changed; add that scene to
`--only` or run a full build. It assumes the reused scenes' code is
unchanged and does not notice edits to them or to shared helpers and the
theme, so run a full build without `--only` before reviewing a final cut
or shipping. `--only` cannot be combined with `--force`.

## 6. Generate narration and render

Prefer keyless Azure CLI authentication for an existing Speech resource:

```dotenv
AZURE_SPEECH_AUTH=cli
AZURE_SPEECH_ENDPOINT=https://<custom-name>.cognitiveservices.azure.com/
```

Put the actual endpoint only in the topic's ignored `.env` or environment,
not in committed source, documentation, or example configuration. Have the
user run `az login --tenant <tenant-id>` and
`az account set --subscription <subscription-id>` themselves, check exit
status, and verify the selected account with `az account show`. Do not print
or copy access tokens. The caller needs Cognitive Services Speech User
access and an existing custom-subdomain endpoint; a regional endpoint is
not sufficient. Do not create domains (an irreversible operation), grant
roles, change firewall settings, or reenable API keys to work around errors.

The skill runtime needs `azure-identity>=1.25,<2` and
`azure-cognitiveservices-speech>=1.52,<2` in addition to Manim. Restore the
package dependencies, not application dependencies. CLI mode uses
`AzureCliCredential` and the Speech SDK's token-credential support. Tokens
are obtained from the CLI as needed and never saved in output/cache files.
There is no credential-chain or key fallback. Keep API keys disabled when
organizational policy requires it.

Environment values override `.env`. Without an explicit auth mode, an
endpoint selects CLI mode; otherwise legacy key mode is retained. In CLI
mode, key and region settings are ignored. Optional key mode requires
`AZURE_SPEECH_AUTH=key`, `AZURE_SPEECH_KEY`, and `AZURE_SPEECH_REGION`; use
it only if policy permits it. Never request secrets in chat.

`check` is local-only: it validates configuration/dependencies but does not
test login, RBAC, or connectivity. Silent previews require no Azure login.
For narrated builds, the process must run as the same OS user with access
to the CLI login cache. An already-running Copilot app can use that cache
but will not inherit environment variables set in a separate terminal;
use the local `.env` for endpoint settings. Disable shell tracing and SDK
debug logging. On login/authorization failures, report the error and ask
the user/resource owner to resolve it, rather than changing Azure settings.

Before sending narration, get the user's approval for the text, destination
resource/region, and potential Azure charges unless already authorized.
Do not create resources or change permissions as part of video generation.
Only narration text is sent, not code or source documents.

```powershell
uv run python "<skill-dir>\scripts\video.py" build "<topic>" --quality high
uv run python "<skill-dir>\scripts\video.py" review "<topic>" --quality high
```

Normal builds fail if narration cannot be generated; never hide a failed
speech request by silently falling back. `--force` regenerates all clips
and may incur charges again. Cache keys include the text and synthesis
configuration; changing one segment regenerates only that segment.

### Captions

Narrated builds write SubRip captions, `out/<topic>-<resolution>.srt`, beside
the MP4 by default. Pass `--no-captions` to skip them; a build without
captions also removes a stale `.srt` from an earlier build of the same
output. Pass `--embed-captions` to also add the captions to the MP4 as a soft
subtitle track (`mov_text`) that viewers can switch in the player; it is off
by default.

Each cue is placed with the clip's word timings, offset by the clip's
`video_start` in the build manifest, so an `--only` build shifts the captions
of reused scenes along with their video; `--no-captions` and
`--embed-captions` work the same way with `--only`. Every `[n]` pause, and
any measured silence of 0.8 seconds or more, ends a cue. Otherwise cues
break at sentence and clause boundaries, with at most two lines of 42
characters, and last one to seven seconds without overlapping; a cue is
shorter only when the next one or the end of the video comes first. The
text is the script as written, minus pause markup such as `[0.4]`; other
symbols, such as `x < y`, stay. Spelled-out letters such as `A P I` are
shown as `API`. For other phonetic spellings, map the spoken words to the
caption text in `script.py`:

```python
CAPTION_REPLACEMENTS = {"sequel server": "SQL Server"}
```

Silent previews never write captions, because their timings are estimates.
Key mode has no measured word boundaries, so its captions spread each
clip's words by length within the measured clip duration; the build reports
how many clips used estimated timings. CLI mode gives the most accurate
captions. Spot-check a few cues against the audio before publishing.

The kit escapes narration as SSML. CLI mode uses the public-Azure custom
endpoint with the Speech SDK; optional key mode uses regional REST.
It does not use M365 browser TTS, an undocumented endpoint, or ElevenLabs.

## 7. Review and hand off

Review the final-resolution contact sheets, the per-scene timing table, and
silence detection. Slack over about six seconds or pauses over 2.5 seconds
need inspection; fix animation durations or narration where appropriate.
Check that the joined final file has an audio stream. Review the end of
each clip for cut-off speech.

Report the path, duration, and resolution of the final MP4, and the path of
its `.srt` captions unless they were disabled. Clearly label
silent previews. State exactly what was reviewed; if you cannot listen,
say so and name words to spot-check, especially "idempotency", "ledger",
"debit", "credit", and "settlement". Do not claim a successful narrated
render from only a silent or mocked test.

Do not commit or publish generated video or narration unless asked.
