"""Azure AI Speech synthesis and narration cache, independent of Manim."""

from __future__ import annotations

import hashlib
import html
import importlib.metadata
import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from xml.etree import ElementTree as ET

WORDS_PER_SECOND = 2.5
OUTPUT_FORMAT = "audio-24khz-96kbitrate-mono-mp3"
SSML_NS = "http://www.w3.org/2001/10/synthesis"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"


def work_directory(project: Path) -> Path:
    """Stable, project-specific artifact storage outside source and Git trees."""
    project = Path(project).resolve()
    override = os.environ.get("EXPLAINER_WORK_ROOT")
    if override:
        root = Path(override).expanduser()
        if not root.is_absolute():
            raise ValueError("EXPLAINER_WORK_ROOT must be an absolute path outside repositories")
    else:
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        if not base.is_absolute():
            raise ValueError("The user data directory must be an absolute path")
        root = base / "andrejky-agent-kit" / "explainer-video"
    identity = hashlib.sha256(os.path.normcase(str(project)).encode("utf-8")).hexdigest()[:16]
    name = re.sub(r"[^A-Za-z0-9_-]", "-", project.name)[:60] or "video"
    workspace = (root / f"{name}-{identity}").resolve()
    if workspace.is_relative_to(project):
        raise ValueError("Generated files must be outside the source project; choose another EXPLAINER_WORK_ROOT")
    for parent in (workspace, *workspace.parents):
        if (parent / ".git").exists():
            raise ValueError("Generated files must be outside Git repositories; choose another EXPLAINER_WORK_ROOT")
    return workspace


def load_script(project: Path) -> dict:
    path = project / "script.py"
    if not path.is_file():
        raise ValueError(f"Missing narration script: {path}")
    # Read source on each run so rapid same-size edits cannot reuse stale bytecode.
    return runpy.run_path(str(path))


def dotenv(path: Path) -> dict[str, str]:
    """Read simple KEY=value entries; no interpolation or shell execution."""
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        if not sep:
            raise ValueError(f"Expected KEY=value in {path}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def setting(project: Path, name: str) -> str:
    if name in os.environ:
        return os.environ[name].strip()
    return dotenv(project / ".env").get(name, "").strip()


def speech_region(project: Path) -> str:
    region = setting(project, "AZURE_SPEECH_REGION")
    if region and not re.fullmatch(r"[a-z][a-z0-9]{1,39}", region):
        raise ValueError("AZURE_SPEECH_REGION must be a public Azure region name, such as eastus")
    return region


def speech_credentials(project: Path) -> tuple[str, str]:
    key = setting(project, "AZURE_SPEECH_KEY")
    region = speech_region(project)
    if not key or not region:
        raise ValueError("Set AZURE_SPEECH_KEY and AZURE_SPEECH_REGION, or request an explicit --silent preview")
    return key, region


def speech_auth(project: Path) -> tuple[str, str]:
    endpoint = setting(project, "AZURE_SPEECH_ENDPOINT")
    mode = setting(project, "AZURE_SPEECH_AUTH") or ("cli" if endpoint else "key")
    if mode not in ("cli", "key"):
        raise ValueError("AZURE_SPEECH_AUTH must be cli or key")
    if mode == "key":
        return mode, ""
    if not re.fullmatch(
        r"https://[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\.cognitiveservices\.azure\.com/?",
        endpoint, re.IGNORECASE,
    ):
        raise ValueError(
            "CLI authentication requires AZURE_SPEECH_ENDPOINT=https://<custom-name>.cognitiveservices.azure.com/ "
            "(public Azure HTTPS resource root, not a regional endpoint)"
        )
    return mode, endpoint.lower().rstrip("/") + "/"


def check_cli_dependencies() -> None:
    if shutil.which("az") is None:
        raise ValueError("Azure CLI is missing from PATH; install it and run az login in the resource's tenant")
    for package in ("azure-identity", "azure-cognitiveservices-speech"):
        try:
            version = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            raise ValueError(f"{package} is missing; restore the skill package dependencies with uv sync") from None
        minimum = (1, 52) if package == "azure-cognitiveservices-speech" else (1, 25)
        parts = tuple(int(part) for part in version.split(".")[:2])
        if parts < minimum or parts >= (2, 0):
            raise ValueError(f"{package} requires >={minimum[0]}.{minimum[1]},<2; run uv sync")


def synthesize_cli(endpoint: str, body: bytes) -> tuple[bytes, list[list]]:
    """Use only the CLI credential, never a fallback credential chain or a key."""
    from azure.core.exceptions import ClientAuthenticationError
    from azure.identity import AzureCliCredential, CredentialUnavailableError
    import azure.cognitiveservices.speech as speechsdk

    with AzureCliCredential(process_timeout=30) as credential:
        try:
            # Fail with actionable guidance before entering the native SDK callback.
            credential.get_token(TOKEN_SCOPE)
        except (ClientAuthenticationError, CredentialUnavailableError):
            raise RuntimeError(
                "Azure CLI authentication failed. Run az login --tenant <tenant-id> and "
                "az account set --subscription <subscription-id> in this user's environment. "
                "No API-key fallback was attempted."
            ) from None
        try:
            config = speechsdk.SpeechConfig(endpoint=endpoint, token_credential=credential)
            config.set_speech_synthesis_output_format(
                speechsdk.SpeechSynthesisOutputFormat.Audio24Khz96KBitRateMonoMp3,
            )
            config.set_property(speechsdk.PropertyId.SpeechServiceResponse_RequestWordBoundary, "true")
            synthesizer = speechsdk.SpeechSynthesizer(speech_config=config, audio_config=None)
            words: list[list] = []

            def on_word(event):
                if event.boundary_type == speechsdk.SpeechSynthesisBoundaryType.Word:
                    span = getattr(event, "duration", None)
                    words.append([
                        event.text, round(event.audio_offset / 1e7, 3),
                        round(span.total_seconds(), 3) if hasattr(span, "total_seconds") else 0.0,
                        int(event.text_offset),
                    ])

            synthesizer.synthesis_word_boundary.connect(on_word)
            result = synthesizer.speak_ssml_async(body.decode("utf-8")).get()
        except RuntimeError:
            raise RuntimeError(
                "Azure Speech SDK failed. Check CLI login, custom endpoint, network access, "
                "and Cognitive Services Speech User permissions. No API-key fallback was attempted."
            ) from None
        if result.reason != speechsdk.ResultReason.SynthesizingAudioCompleted:
            if result.reason == speechsdk.ResultReason.Canceled:
                # Native error_details can contain request data; do not log them.
                code = result.cancellation_details.error_code.name
                raise RuntimeError(
                    f"Azure Speech synthesis canceled ({code}). Check CLI login, Speech User permissions, "
                    "endpoint/network access, voice, and quota. No API-key fallback was attempted."
                )
            raise RuntimeError("Azure Speech SDK did not complete synthesis; no audio was cached")
        audio = bytes(result.audio_data)
        if not audio:
            raise RuntimeError("Azure Speech returned empty audio")
        return audio, words


PAUSE_TOKEN = re.compile(r"\[(\d+(?:\.\d+)?)\]")
# Neural voices barely pause at ";" and often run a question straight into its answer.
DEFAULT_PAUSES = {";": 0.35, "?": 0.4}


def spoken_parts(text: str, pauses: dict[str, float]) -> list[str | float]:
    """Split narration into text and pause seconds. "[0.5]" is an explicit pause; a ";" is spoken
    as a period plus a pause, and a mid-text "?" gets a pause unless one is written after it."""
    if pauses.get(";"):
        text = re.sub(r";(?!\s*\[)\s*", f". [{pauses[';']}] ", text)
    if pauses.get("?"):
        text = re.sub(r"\?\s+(?=[^\s\[])", f"? [{pauses['?']}] ", text)
    parts: list[str | float] = []
    for k, piece in enumerate(PAUSE_TOKEN.split(text)):
        if k % 2:
            seconds = float(piece)
            if not 0 < seconds <= 5:
                raise ValueError("Narration pauses must be between 0 and 5 seconds")
            parts.append(seconds)
        elif piece.strip():
            parts.append(re.sub(r"\s+", " ", piece).strip())
    return parts


APOSTROPHES = re.compile("['\u2018\u2019\u02bc]")
NUMBER_SEPARATOR = re.compile(r"(?<=\d)[,.](?=\d)")
WORD = re.compile(r"[^\W_]+")


def tokens(text: str) -> list[str]:
    """Case-folded words used to match cues to narration. Apostrophes and digit-group separators
    join ("don't" -> dont, "10,000" -> 10000); spaces, hyphens, dashes, and other symbols separate."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return WORD.findall(NUMBER_SEPARATOR.sub("", APOSTROPHES.sub("", text)))


def spoken_tokens(text: str, pauses: dict[str, float]) -> list[str]:
    return [w for part in spoken_parts(text, pauses) if isinstance(part, str) for w in tokens(part)]


def _spelled(letters: list[str], k: int, word: str) -> int:
    """Length of the single-letter run at letters[k:] that spells word (A P I / API), else 0."""
    n = len(word)
    if n < 2 or not word.isalpha() or k + n > len(letters):
        return 0
    run = letters[k:k + n]
    return n if all(len(c) == 1 for c in run) and "".join(run) == word else 0


def find_phrase(spoken: list[str], start: int, phrase: str) -> tuple[int, int] | None:
    """(first, end) token indexes of the first match of phrase at or after start, or None.
    Words match whole tokens only; an acronym also matches the same letters spelled out singly."""
    target = tokens(phrase)
    if not target:
        raise ValueError("Cue phrase must contain letters or digits")
    for first in range(start, len(spoken)):
        i, j = first, 0
        while j < len(target) and i < len(spoken):
            if spoken[i] == target[j]:
                i, j = i + 1, j + 1
            elif n := _spelled(spoken, i, target[j]):
                i, j = i + n, j + 1
            elif n := _spelled(target, j, spoken[i]):
                i, j = i + 1, j + n
            else:
                break
        if j == len(target):
            return first, i
    return None


def ssml(text: str, voice: str, language: str, rate: str, pauses: dict[str, float] | None = None) -> bytes:
    root = ET.Element("speak", {"xmlns": SSML_NS, "version": "1.0", XML_LANG: language})
    node = ET.SubElement(root, "voice", {"name": voice})
    prosody = ET.SubElement(node, "prosody", {"rate": rate})
    last = None
    for part in spoken_parts(text, DEFAULT_PAUSES if pauses is None else pauses):
        if isinstance(part, float):
            last = ET.SubElement(prosody, "break", {"time": f"{round(part * 1000)}ms"})
        elif last is None:
            prosody.text = part
        else:
            last.tail = " " + part
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def estimate_words(parts: list[str | float], seconds: float) -> list[list]:
    """Spread tokens over a clip by character weight, keeping explicit pauses; used without word timings."""
    pause_total = sum(p for p in parts if isinstance(p, float))
    words = [w for p in parts if isinstance(p, str) for w in tokens(p)]
    weight = sum(len(w) + 1 for w in words) or 1
    speech = max(seconds - pause_total - 0.2, 0.1)
    out, t = [], 0.05
    for part in parts:
        if isinstance(part, float):
            t += part
            continue
        for w in tokens(part):
            out.append([w, round(t, 3)])
            t += speech * (len(w) + 1) / weight
    return out


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def align_words(events: list, expected: list[str]) -> list[list] | None:
    """Map Azure word-boundary events [text, start, duration, text_offset] onto the narration's
    tokens as [token, start seconds]. Returns None when the events are malformed or do not cover
    the narration exactly.

    After an inline <break>, the SDK can emit an extra event whose text is the current word plus
    the rest of the sentence, followed by normal events for those words (Speech SDK issue #3068).
    Such an event is reduced to the words not repeated by the events after it. Any other multi-word
    event is split and its words are spread over its duration.
    """
    parsed = []
    last_start, last_offset = 0.0, -1
    for event in events:
        if not isinstance(event, (list, tuple)) or not 2 <= len(event) <= 4 or not isinstance(event[0], str):
            return None
        start, span, offset = event[1], (event[2] if len(event) > 2 else 0.0), (event[3] if len(event) > 3 else -1)
        if not all(_number(v) for v in (start, span, offset)) or start < 0 or span < 0 or offset < -1:
            return None
        if start + 0.001 < last_start:
            return None
        if offset >= 0:
            if offset <= last_offset:
                return None
            last_offset = offset
        last_start = start
        words = tokens(html.unescape(event[0]))
        if words:
            parsed.append([words, start, span, offset])
    chars, stamps = [], []
    for k, (words, start, span, offset) in enumerate(parsed):
        later = parsed[k + 1][0] if k + 1 < len(parsed) else []
        if len(words) > 1 and offset < 0:
            if chars and chars[-1] == words[0]:
                words = words[1:]
            if later and later[0] in words:
                words = words[:words.index(later[0])]
        if not words:
            continue
        if len(words) > 1 and span <= 0:
            span = max((parsed[k + 1][1] if later else start) - start, 0.0)
        total, seen = sum(len(w) for w in words), 0
        for w in words:
            stamps.extend([round(start + span * seen / total, 3)] * len(w))
            chars.append(w)
            seen += len(w)
    if "".join(chars) != "".join(expected):
        return None
    out, pos = [], 0
    for w in expected:
        out.append([w, stamps[pos]])
        pos += len(w)
    return out


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("Azure Speech returned a redirect; refusing to forward the credential")


def synthesize(key: str, region: str, body: bytes) -> bytes:
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
            "User-Agent": "andrejky-agent-kit",
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=120) as response:
            audio = response.read()
    except urllib.error.HTTPError as exc:
        # Response bodies may echo user text. Keep them out of logs.
        status = exc.code
        exc.close()
        raise RuntimeError(
            f"Azure Speech failed (HTTP {status}). Check the resource key, region, voice, and quota."
        ) from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError("Azure Speech connection failed or timed out; no silent fallback was used") from None
    if not audio:
        raise RuntimeError("Azure Speech returned empty audio")
    return audio


def probe_seconds(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    seconds = float(result.stdout.strip())
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"Invalid media duration for {path}")
    return seconds


class Narration:
    def __init__(self, project: Path, *, silent: bool | None = None):
        self.project = Path(project).resolve()
        self.audio = work_directory(self.project) / "audio"
        self.silent = os.environ.get("EXPLAINER_SILENT") == "1" if silent is None else silent
        script = load_script(self.project)
        self.segments = script.get("SEGMENTS")
        if not isinstance(self.segments, dict) or not self.segments:
            raise ValueError("SEGMENTS must be a nonempty dictionary")
        for key, text in self.segments.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key):
                raise ValueError("Segment names must start with a letter and contain only letters, digits, _ or -")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Segment {key} must contain nonempty narration text")
        self.voice = script.get("VOICE_NAME", "en-US-Andrew:DragonHDLatestNeural")
        self.language = script.get("LANGUAGE", "en-US")
        self.rate = script.get("SPEECH_RATE", "0%")
        if not isinstance(self.voice, str) or not re.fullmatch(r"[A-Za-z0-9-]+(:[A-Za-z0-9]+)?", self.voice):
            raise ValueError(
                "VOICE_NAME must be an Azure voice short name, optionally with one ':Variant' suffix "
                "(for example en-US-Andrew:DragonHDLatestNeural)"
            )
        if not isinstance(self.language, str) or not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", self.language):
            raise ValueError("LANGUAGE must be a locale such as en-US")
        if not isinstance(self.rate, str) or not re.fullmatch(r"[+-]?\d+%", self.rate):
            raise ValueError("SPEECH_RATE must be a percentage string")
        if not -50 <= int(self.rate[:-1]) <= 100:
            raise ValueError("SPEECH_RATE must be between -50% and 100%")
        self.pauses = {**DEFAULT_PAUSES, **script.get("PAUSES", {})}
        if any(k not in DEFAULT_PAUSES or not isinstance(v, (int, float)) or not 0 <= v <= 2
               for k, v in self.pauses.items()):
            raise ValueError("PAUSES maps ';' or '?' to seconds between 0 and 2")
        for text in self.segments.values():
            spoken_parts(text, self.pauses)
        self.caption_replacements = script.get("CAPTION_REPLACEMENTS", {})
        if not isinstance(self.caption_replacements, dict) or any(
            not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip()
            for k, v in self.caption_replacements.items()
        ):
            raise ValueError("CAPTION_REPLACEMENTS maps spoken text to nonempty caption text")
        self.auth_mode, self.endpoint = ("key", "") if self.silent else speech_auth(self.project)
        self.region = "" if self.silent or self.auth_mode == "cli" else speech_region(self.project)

    @classmethod
    def beside(cls, file: str) -> Narration:
        return cls(Path(file).parent)

    def clip(self, key: str) -> Path:
        if key not in self.segments:
            raise ValueError(f"Unknown narration segment: {key}")
        return self.audio / f"{key}.mp3"

    def digest(self, key: str) -> str:
        payload = {
            "provider": "azure-speech-rest-v1", "text": self.segments[key],
            "voice": self.voice, "language": self.language, "rate": self.rate,
            "region": self.region, "format": OUTPUT_FORMAT, "pauses": self.pauses,
        }
        if self.auth_mode == "cli":
            payload.update(provider="azure-speech-sdk-cli-v2", endpoint=self.endpoint)
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def metadata(self, key: str) -> dict | None:
        path = self.clip(key).with_suffix(".json")
        if not path.exists():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raise ValueError(f"Invalid audio cache metadata: {path}; regenerate with --force") from None
        if not isinstance(value, dict):
            raise ValueError(f"Invalid audio cache metadata: {path}; regenerate with --force")
        return value

    def has_audio(self, key: str) -> bool:
        if self.silent:
            return False
        meta = self.metadata(key)
        path = self.clip(key)
        if not path.is_file() or meta is None or meta.get("digest") != self.digest(key):
            return False
        seconds = meta.get("seconds")
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError(f"Invalid cached duration for {key}; regenerate with --force")
        return meta.get("audio_sha256") == hashlib.sha256(path.read_bytes()).hexdigest()

    def duration(self, key: str) -> float:
        if self.has_audio(key):
            return self.metadata(key)["seconds"]
        if not self.silent:
            raise ValueError(f"Missing or stale narration for {key}; generate audio or use --silent")
        parts = spoken_parts(self.segments[key], self.pauses)
        words = sum(len(p.split()) for p in parts if isinstance(p, str))
        return words / WORDS_PER_SECOND + sum(p for p in parts if isinstance(p, float)) + 0.4

    def timed_words(self, key: str) -> tuple[list[list], bool]:
        """([token, start seconds] for each spoken token, measured). Timings are measured when the
        cached clip has valid Azure word boundaries, otherwise estimated from word length and pauses."""
        if self.has_audio(key):
            events = self.metadata(key).get("words")
            if events:
                aligned = align_words(events, spoken_tokens(self.segments[key], self.pauses))
                if aligned is not None:
                    return aligned, True
        return estimate_words(spoken_parts(self.segments[key], self.pauses), self.duration(key)), False

    def generate(self, *, force: bool = False) -> None:
        if self.silent:
            raise ValueError("Cannot generate audio in silent mode")
        missing = [key for key in self.segments if force or not self.has_audio(key)]
        if not missing:
            print(f"Using {len(self.segments)} cached Azure narration clips")
            return
        if self.auth_mode == "cli":
            check_cli_dependencies()
        else:
            api_key, region = speech_credentials(self.project)
        self.audio.mkdir(parents=True, exist_ok=True)
        for key in missing:
            print(f"Synthesizing {key}", flush=True)
            body = ssml(self.segments[key], self.voice, self.language, self.rate, self.pauses)
            words = None
            if self.auth_mode == "cli":
                content, words = synthesize_cli(self.endpoint, body)
                if words and align_words(words, spoken_tokens(self.segments[key], self.pauses)) is None:
                    print(f"WARNING: Azure word timings for '{key}' are malformed; its cues will use estimates",
                          flush=True)
                    words = None
            else:
                content = synthesize(api_key, region, body)
            clip = self.clip(key)
            temp_audio = clip.with_suffix(".mp3.part")
            temp_meta = clip.with_suffix(".json.part")
            try:
                temp_audio.write_bytes(content)
                seconds = probe_seconds(temp_audio)
                temp_meta.write_text(json.dumps({
                    "digest": self.digest(key), "seconds": seconds,
                    "audio_sha256": hashlib.sha256(content).hexdigest(),
                    "words": words or None,
                }), encoding="utf-8")
                temp_audio.replace(clip)
                temp_meta.replace(clip.with_suffix(".json"))
            finally:
                temp_audio.unlink(missing_ok=True)
                temp_meta.unlink(missing_ok=True)
        print(f"{len(self.segments)} clips, {sum(self.duration(k) for k in self.segments):.1f} seconds")
