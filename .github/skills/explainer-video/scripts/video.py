"""Cross-platform checks, renders, joins, and visual review for explainer projects."""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

from azure_narration import (
    Narration, check_cli_dependencies, probe_seconds, speech_auth, speech_credentials, work_directory,
)
from captions import finalize, segment_cues, to_srt
from narration_style import lint_narration

QUALITIES = {"low": ("-ql", "480p15"), "medium": ("-qm", "720p30"), "high": ("-qh", "1080p60")}


def scene_order(project: Path) -> list[str]:
    tree = ast.parse((project / "scenes.py").read_text(encoding="utf-8"))
    assignments = [
        node.value for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "ORDER" for target in node.targets)
    ]
    if len(assignments) != 1:
        raise ValueError("scenes.py must declare exactly one literal ORDER list")
    order = ast.literal_eval(assignments[0])
    if not isinstance(order, list) or not order:
        raise ValueError("ORDER must be a nonempty list of scene class names")
    if any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) for name in order):
        raise ValueError("ORDER must contain valid scene class names")
    if len(set(order)) != len(order):
        raise ValueError("ORDER must not contain duplicate scenes")
    classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    if not set(order).issubset(classes):
        raise ValueError("Every scene in ORDER must be defined in scenes.py")
    return order


def say(text: str) -> None:
    """Print narration-derived text even when the console cannot encode some of its characters."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(encoding, "backslashreplace").decode(encoding))


def style_notes(segments: dict[str, str], pauses: dict[str, float]) -> list[str]:
    """Advisory narration lint; a lint failure is reported, never raised."""
    try:
        return lint_narration(segments, pauses)
    except Exception as exc:  # noqa: BLE001 - style notes must never block check or build
        return [f"narration style: skipped ({type(exc).__name__}: {exc})"]


def report_style(project: Path) -> None:
    try:
        narration = Narration(project, silent=True)
    except Exception as exc:  # noqa: BLE001 - loading runs the user's script.py
        say(f"narration style: skipped ({type(exc).__name__}: {exc})")
        return
    notes = style_notes(narration.segments, narration.pauses)
    for note in notes:
        say(note if note.startswith("narration style:") else f"STYLE: {note}")
    if not notes:
        say("OK: narration style (no flagged phrasing)")


def check(project: Path) -> int:
    print(f"Generated files: {work_directory(project)}")
    missing = []
    for executable in ("uv", "ffmpeg", "ffprobe"):
        installed = shutil.which(executable) is not None
        print(f"{'OK' if installed else 'MISSING'}: {executable}")
        if not installed:
            missing.append(executable)
    installed = importlib.util.find_spec("manim") is not None
    print(f"{'OK' if installed else 'MISSING'}: Manim in this Python environment")
    if not installed:
        missing.append("Manim")
    supported_python = (3, 11) <= sys.version_info[:2] < (3, 14)
    print(f"{'OK' if supported_python else 'MISSING'}: supported Python (3.11-3.13)")
    if not supported_python:
        missing.append("supported Python")
    for filename in ("script.py", "scenes.py"):
        if not (project / filename).is_file():
            print(f"MISSING: {filename}")
            missing.append(filename)
    try:
        mode, endpoint = speech_auth(project)
        if mode == "cli":
            check_cli_dependencies()
            print(f"OK: Azure CLI authentication configured for {endpoint}")
            print("  Login, Speech User role, and endpoint connectivity have NOT been tested.")
        else:
            speech_credentials(project)
            print("OK: Azure Speech key and region configured (values not displayed; connection not tested)")
    except ValueError as exc:
        print(f"OPTIONAL for silent preview: {exc}")
    print("Optional: LaTeX for MathTex; Inter font for matching the default style.")
    if missing:
        say("narration style: skipped (fix the missing items first)")
    else:
        report_style(project)
    if missing:
        print("See README setup instructions. No packages were installed.")
    return 1 if missing else 0


def has_audio(path: Path) -> bool:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return "audio" in result.stdout.splitlines()


def clip_format(path: Path) -> dict:
    """Stream properties that must match across clips for the stream-copy join."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    streams = json.loads(result.stdout).get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise RuntimeError(f"{path.name} has no video stream")
    return {
        "video": f"{video.get('codec_name')} {video.get('width')}x{video.get('height')} @ {video.get('r_frame_rate')} fps",
        "audio": audio and f"{audio.get('codec_name')} {audio.get('sample_rate')} Hz x{audio.get('channels')}",
    }


def require_media_tools() -> None:
    for name in ("ffmpeg", "ffprobe"):
        if shutil.which(name) is None:
            raise ValueError(f"{name} is required on PATH; see README setup instructions")


def write_captions(narration: Narration, order: list[str], timings: dict, path: Path, duration: float) -> int:
    """Write SubRip captions for the joined video, placing each clip at its recorded video_start."""
    cues, estimated = [], []
    for scene in order:
        for event in timings[scene]:
            key = event["key"]
            words, measured = narration.timed_words(key)
            if not measured:
                estimated.append(key)
            cues += segment_cues(
                narration.segments[key], words, event["seconds"],
                event["video_start"], narration.caption_replacements,
            )
    cues = finalize(cues, duration)
    path.write_bytes(to_srt(cues).encode("utf-8"))
    if estimated:
        print(f"Captions for {len(estimated)} clip(s) use estimated word timings (no measured word boundaries)")
    return len(cues)


def parse_only(value: str, order: list[str]) -> set[str]:
    scenes = {name.strip() for name in value.split(",") if name.strip()}
    if not scenes:
        raise ValueError("--only needs at least one scene name")
    unknown = sorted(scenes - set(order))
    if unknown:
        raise ValueError(f"--only scenes not in ORDER: {', '.join(unknown)}; choose from {', '.join(order)}")
    return scenes


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def segment_fingerprint(narration: Narration, key: str) -> str | None:
    """Identifies what a scene was timed against: the exact audio (if narrated) plus the duration and
    word timings its cues used, so new word events or a changed aligner also invalidate reuse."""
    if key not in narration.segments or not (narration.silent or narration.has_audio(key)):
        return None
    words, measured = narration.timed_words(key)
    payload = {
        "audio": None if narration.silent else narration.metadata(key)["audio_sha256"],
        "seconds": narration.duration(key), "words": words, "measured": measured,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def reusable_render(scene: str, record_path: Path, clip: Path, narration: Narration) -> list:
    """Timings of a previous render that still matches this build's mode and narration, else ValueError."""
    if not record_path.is_file() or not clip.is_file():
        raise ValueError("no previous render at this quality")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        recorded_scene, silent, clip_sha256, fingerprints, timings = (
            record["scene"], record["silent"], record["clip_sha256"],
            dict(record["narration"]), list(record["timings"]))
    except (ValueError, KeyError, TypeError):
        raise ValueError("its render record is unreadable") from None
    # Case-insensitive file systems would otherwise match a scene renamed only by case.
    if recorded_scene != scene:
        raise ValueError(f"its render was recorded as {recorded_scene}")
    if silent != narration.silent:
        raise ValueError(f"its last render at this quality was {'silent' if silent else 'narrated'}")
    if clip_sha256 != file_sha256(clip):
        raise ValueError("its video was replaced after it was recorded")
    for key, fingerprint in fingerprints.items():
        if segment_fingerprint(narration, key) != fingerprint:
            raise ValueError(f"narration '{key}' changed since it was rendered")
    return timings


def build(project: Path, quality: str, silent: bool, force: bool, only: str | None = None,
          captions: bool = True, embed_captions: bool = False) -> Path:
    project = project.resolve()
    workspace = work_directory(project)
    require_media_tools()
    if importlib.util.find_spec("manim") is None:
        raise ValueError("Manim is missing; run uv sync first")
    order = scene_order(project)
    selected = parse_only(only, order) if only is not None else set(order)
    narration = Narration(project, silent=silent)
    style = style_notes(narration.segments, narration.pauses)
    if style:
        say(f"{len(style)} narration style note(s):\n  " + "\n  ".join(style))
    flag, resolution = QUALITIES[quality]
    media = workspace / "media"
    records = media / "renders" / resolution
    clip_dir = media / "videos" / "scenes" / resolution
    reused = {}
    for scene in order:
        if scene not in selected:
            try:
                reused[scene] = reusable_render(
                    scene, records / f"{scene}.json", clip_dir / f"{scene}.mp4", narration)
            except ValueError as reason:
                raise ValueError(
                    f"Cannot reuse {scene}: {reason}. Add it to --only, or run a full build "
                    f"at this quality{' with --silent' if silent else ''}."
                ) from None
    if silent:
        print("SILENT PREVIEW: estimated timings, no cloud calls, no cached audio")
    else:
        narration.generate(force=force)
    print(f"Generated files: {workspace}")
    out_dir = workspace / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / f"build-{resolution}.json"
    # A failed rebuild must not leave old timings pointing at partially replaced scenes.
    manifest_path.unlink(missing_ok=True)
    records.mkdir(parents=True, exist_ok=True)
    temp_dir = workspace / "tmp"
    temp_dir.mkdir(exist_ok=True)
    env = dict(
        os.environ, EXPLAINER_SILENT="1" if silent else "0",
        PYTHONDONTWRITEBYTECODE="1", TMP=str(temp_dir), TEMP=str(temp_dir), TMPDIR=str(temp_dir),
    )
    clips = []
    timings = {}
    scene_starts = {}
    stale_kit = set()
    elapsed = 0.0
    for scene in order:
        clip = clip_dir / f"{scene}.mp4"
        clips.append(clip)
        if scene in reused:
            print(f"Reusing {scene} ({resolution})", flush=True)
            timings[scene] = reused[scene]
            continue
        log = workspace / f"media-{scene}.log"
        timing_path = media / "narration" / f"{scene}.json"
        record_path = records / f"{scene}.json"
        # A failed render must not leave the previous clip to be paired with new timings.
        for stale in (record_path, timing_path, clip):
            stale.unlink(missing_ok=True)
        print(f"Rendering {scene} ({resolution})", flush=True)
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "manim", flag, "--disable_caching",
                 "--progress_bar", "none", "--media_dir", str(media), str(project / "scenes.py"), scene],
                cwd=workspace, env=env, stdout=stream, stderr=subprocess.STDOUT,
            )
        if result.returncode:
            raise RuntimeError(f"Rendering {scene} failed; see {log}")
        if not clip.is_file() or not timing_path.is_file():
            raise RuntimeError(f"{scene} did not produce a video and Narrated timing record; see {log}")
        if has_audio(clip) == silent:
            raise RuntimeError(f"{scene} has an unexpected audio stream state; see {log}")
        timings[scene] = json.loads(timing_path.read_text(encoding="utf-8"))
        # Lets a later --only build reuse this exact render at this quality.
        record_path.write_text(json.dumps({
            "scene": scene, "silent": silent, "clip_sha256": file_sha256(clip), "timings": timings[scene],
            "narration": {e["key"]: segment_fingerprint(narration, e["key"]) for e in timings[scene]},
        }, indent=2), encoding="utf-8")
    if reused:
        # Reused clips may come from an older Manim or config; stream copy needs identical formats.
        formats = {scene: clip_format(clip) for scene, clip in zip(order, clips)}
        expected = next(formats[s] for s in order if s not in reused)
        describe = lambda f: f"{f['video']}, audio {f['audio'] or 'none'}"
        for scene, found in formats.items():
            if found != expected:
                raise RuntimeError(
                    f"{scene} clip is {describe(found)} but this build is {describe(expected)}; "
                    "add it to --only or run a full build"
                )
    for scene, clip in zip(order, clips):
        # Scene-relative times become final-video times by adding the scene's start in the joined video.
        scene_starts[scene] = round(elapsed, 3)
        for event in timings[scene]:
            event["video_start"] = round(elapsed + event["start"], 3)
            if "cues" not in event:
                # Written by an older copied explainer_kit.py; null means "not recorded", unlike [].
                stale_kit.add(scene)
                event["cues"] = None
                event.setdefault("words_estimated", None)
            for cue in event["cues"] or []:
                cue["video_spoken"] = round(event["video_start"] + cue["offset"], 3)
                cue["video_fired"] = round(elapsed + cue["fired"], 3)
        elapsed += probe_seconds(clip)
    suffix = "-silent" if silent else ""
    output = out_dir / f"{project.name}-{resolution}{suffix}.mp4"
    temporary = output.with_suffix(".part.mp4")
    subtitles = output.with_suffix(".srt")
    subtitles_part = output.with_suffix(".part.srt")
    muxed = output.with_suffix(".subs.mp4")
    cue_count = 0
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", dir=clips[0].parent, delete=False, encoding="utf-8") as stream:
        concat = Path(stream.name)
        for clip in clips:
            stream.write(f"file '{clip.name}'\n")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(concat), "-c", "copy", "-movflags", "+faststart", str(temporary)],
            check=True,
        )
        duration = probe_seconds(temporary)
        if has_audio(temporary) == silent:
            raise RuntimeError("Joined video has an unexpected audio stream state")
        if captions and not silent:
            cue_count = write_captions(narration, order, timings, subtitles_part, duration)
            if embed_captions:
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(temporary), "-f", "srt",
                     "-i", str(subtitles_part), "-map", "0", "-map", "1", "-c", "copy", "-c:s", "mov_text",
                     "-movflags", "+faststart", str(muxed)],
                    check=True,
                )
                muxed.replace(temporary)
        # Settle the sidecar first: if it is locked, the previous video and captions stay paired.
        if cue_count:
            subtitles_part.replace(subtitles)
        else:
            subtitles.unlink(missing_ok=True)
        try:
            temporary.replace(output)
        except OSError:
            subtitles.unlink(missing_ok=True)
            raise
    finally:
        concat.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
        subtitles_part.unlink(missing_ok=True)
        muxed.unlink(missing_ok=True)
    manifest = {
        "output": output.name, "resolution": resolution, "silent": silent,
        "duration": duration, "order": order, "reused": [s for s in order if s in reused],
        "scene_starts": scene_starts, "timings": timings,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    flagged = [w for events in timings.values() for event in events for w in event.get("warnings", [])]
    if flagged:
        print(f"{len(flagged)} pacing warning(s):\n  " + "\n  ".join(flagged))
    if stale_kit:
        print(
            f"WARNING: {', '.join(sorted(stale_kit))} used an older copied explainer_kit.py, so cue "
            "timings were not recorded (cues: null). Copy scripts/explainer_kit.py and "
            "scripts/azure_narration.py from the skill into the topic folder again."
        )
    print(f"{output}\n{duration:.1f} seconds, {resolution}, {'silent preview' if silent else 'narrated'}")
    if cue_count:
        embedded = ", also embedded as a soft subtitle track" if embed_captions else ""
        print(f"{subtitles}\n{cue_count} captions{embedded}")
    elif silent:
        print("No captions for a silent preview (timings are estimates)")
    if reused:
        print(f"Reused {len(reused)} of {len(order)} scenes from earlier renders; run a full build before shipping.")
    return output


def review(project: Path, quality: str, step: float) -> None:
    workspace = work_directory(project)
    require_media_tools()
    if not math.isfinite(step) or step <= 0:
        raise ValueError("--step must be a positive finite number of seconds")
    resolution = QUALITIES[quality][1]
    manifest_path = workspace / "out" / f"build-{resolution}.json"
    if not manifest_path.is_file():
        raise ValueError(f"Build at {quality} quality before reviewing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    destination = workspace / "review"
    destination.mkdir(exist_ok=True)
    print("Reviewing the last completed build, using its recorded narration timings.")
    for scene in manifest["order"]:
        clip = workspace / "media" / "videos" / "scenes" / resolution / f"{scene}.mp4"
        duration = probe_seconds(clip)
        events = manifest["timings"][scene]
        narration = sum(event["seconds"] for event in events)
        rows = max(1, math.ceil(duration / step / 4))
        sheet = destination / f"{scene}.png"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), "-vf",
             f"fps=1/{step},scale=427:240,tile=4x{rows}", "-frames:v", "1", "-update", "1", str(sheet)],
            check=True,
        )
        flag = " CHECK: excess slack" if duration - narration > 6 else ""
        estimate = " (estimated)" if manifest["silent"] else ""
        print(f"{scene}: video {duration:.1f}s, narration {narration:.1f}s{estimate}, slack {duration - narration:.1f}s{flag}")
        print(f"  {sheet}")
    joined = workspace / "out" / manifest["output"]
    if manifest["silent"]:
        print("Silent preview: speech and silence detection were not reviewed.")
        return
    if not has_audio(joined):
        raise RuntimeError("The final narrated video has no audio stream")
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(joined), "-af", "silencedetect=n=-45dB:d=2.5", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    silences = [line for line in result.stderr.splitlines() if re.search(r"silence_(start|end)", line)]
    print("Silences longer than 2.5 seconds:\n" + ("\n".join(silences) if silences else "  none detected"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check").add_argument("project", type=Path)
    builder = commands.add_parser("build")
    builder.add_argument("project", type=Path)
    builder.add_argument("--quality", choices=QUALITIES, default="high")
    builder.add_argument("--silent", action="store_true")
    builder.add_argument("--force", action="store_true")
    builder.add_argument(
        "--only", metavar="SCENES",
        help="comma-separated scenes to re-render; the rest reuse their last matching render at this quality",
    )
    builder.add_argument("--no-captions", dest="captions", action="store_false",
                         help="skip the .srt captions written beside narrated builds")
    builder.add_argument("--embed-captions", action="store_true",
                         help="also mux the captions into the MP4 as a soft subtitle track (off by default)")
    reviewer = commands.add_parser("review")
    reviewer.add_argument("project", type=Path)
    reviewer.add_argument("--quality", choices=QUALITIES, default="low")
    reviewer.add_argument("--step", type=float, default=3)
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    project = args.project.resolve()
    try:
        if not project.is_dir():
            raise ValueError(f"Project directory does not exist: {project}")
        if args.command == "check":
            return check(project)
        if args.command == "build":
            if args.silent and args.force:
                raise ValueError("--force regenerates speech and cannot be used with --silent")
            if args.force and args.only is not None:
                raise ValueError("--force regenerates every clip's speech, so reused scenes would not match; drop --only")
            if args.embed_captions and (args.silent or not args.captions):
                raise ValueError("--embed-captions needs a narrated build with captions enabled")
            build(project, args.quality, args.silent, args.force, args.only, args.captions, args.embed_captions)
        else:
            review(project, args.quality, args.step)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
