"""Opt-in stereo channel analysis stored beside a clip's standard report."""

import json
import math
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path


def _whisper_worker(language):
    """Run on isolated stdin/stdout so timeout can terminate inference."""
    import contextlib
    import hashlib
    import numpy as np
    import whisper

    name = "large-v3-turbo"
    expected, filename = whisper._MODELS[name].rsplit("/", 2)[-2:]
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    checkpoint = cache / "whisper" / filename
    with checkpoint.open("rb") as handle:
        digest = hashlib.sha256()
        for data in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(data)
    if digest.hexdigest() != expected:
        raise RuntimeError("Local Whisper checkpoint failed verification")
    samples = np.frombuffer(sys.stdin.buffer.read(), dtype="<f4").copy()
    with contextlib.redirect_stdout(sys.stderr):
        model = whisper.load_model(str(checkpoint))
        model.set_alignment_heads(whisper._ALIGNMENT_HEADS[name])
        result = model.transcribe(samples, language=language or None, verbose=None,
                                  word_timestamps=True, fp16=model.device.type == "cuda")
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    _whisper_worker(sys.argv[1])
    sys.exit(0)

from src.utils import analysis_store, media_analysis as ma, strata_analyzers as audio
from src.utils import timeline_brain_db
from src.utils.local_media import local_media_input
from src.utils.output_paths import is_inside, write_json_atomically
from src.utils.proc import safe_run
from src.utils.transcription_names import language_code

MODEL = "large-v3-turbo"
VERSION = 1


def resolve_clip(project_root, clip_ref):
    db = Path(timeline_brain_db.db_path_for_project(project_root)).resolve()
    if not db.is_file() or not is_inside(project_root, str(db)):
        raise ValueError("An existing project analysis index is required")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        candidates = analysis_store.clip_candidates(conn, clip_ref)
        if len(candidates) != 1:
            raise ValueError("Clip must resolve uniquely in the existing analysis index")
        clip = dict(conn.execute("SELECT * FROM clips WHERE clip_uuid = ?", candidates).fetchone())
        if clip_ref not in (clip["clip_uuid"], clip["resolve_clip_id"]):
            raise ValueError("Use the indexed clip_uuid or Resolve clip_id")
        return clip


def _transcribe(samples, language):
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONHOME", "PYTHONPATH"}}
    timeout = ma._resolve_active_caps().wall_clock_seconds_per_call or 1800
    result = safe_run([sys.executable, "-I", "-B", __file__, language or ""],
                      input=samples.astype("<f4", copy=False).tobytes(),
                      capture_output=True, timeout=timeout, env=env)
    if result.returncode:
        lines = result.stderr.decode("utf-8", "replace").splitlines()
        raise RuntimeError("Local Whisper failed: " + (lines[-1][:350] if lines else "no diagnostic"))
    return ma._normalize_transcript_payload(json.loads(result.stdout), "whisper_local", language)


def _measure(samples, rate, offset, codec):
    import numpy as np

    positive_limit = 32767 / 32768 if codec in {"pcm_s16le", "pcm_s16be"} else 1.0
    for pos in range(0, len(samples), rate):
        window = samples[pos:pos + rate]
        peak = float(np.max(np.abs(window)))
        energy = float(np.sum(np.square(window, dtype=np.float64)))
        block = max(1, rate // 20)
        blocks = window[:len(window) // block * block].reshape(-1, block)
        low = float(np.percentile(np.mean(blocks ** 2, axis=1), 20)) if blocks.size else 0
        yield {
            "start": offset + pos / rate, "end": offset + (pos + len(window)) / rate,
            "rms_dbfs": 10 * math.log10(energy / len(window)) if energy else None,
            "peak_dbfs": 20 * math.log10(peak) if peak else None,
            "quiet_rms_dbfs_est": 10 * math.log10(low) if low else None,
            "full_scale_fraction": float(np.mean((window >= positive_limit) | (window <= -1))),
        }


def _probe(path, stream):
    probe = ma._ffprobe(path)
    if not probe["success"]:
        raise ValueError(probe.get("error", "FFprobe failed"))
    streams = probe["raw"]["streams"]
    tracks = [item for item in streams if item["codec_type"] == "audio"]
    if stream >= len(tracks) or tracks[stream].get("channels") != 2:
        raise ValueError("The chosen audio stream must have two channels")
    track = tracks[stream]
    video = next((item for item in streams if item["codec_type"] == "video"), track)
    audio_start, video_start = track.get("start_time"), video.get("start_time")
    if (audio_start is None) != (video_start is None):
        raise ValueError("Cannot align the audio and video start times")
    return track, float(audio_start or 0) - float(video_start or 0)


def analyze(project_root, clip, path, channels, stream, language, force):
    source = local_media_input(clip["file_path"])
    valid, errors = ma.validate_output_root(project_root, [source])
    if not valid or not Path(source).is_file():
        raise ValueError("Original source unavailable or output root invalid" + (": " + errors[0] if errors else ""))
    signature = ma._source_file_signature(source)
    results = []
    probe = None
    for channel in channels:
        key = dict(version=VERSION, source=signature, model=MODEL, language=language,
                   clip_uuid=clip["clip_uuid"], stream=stream, channel=channel)
        filename = path / f"stream_{stream}_channel_{channel}.json"
        report = _read_report(filename)
        if not force and report and report.get("key") == key:
            results.append(dict(channel=channel, success=True, cache_hit=True))
            continue
        try:
            if probe is None:
                probe = _probe(source, stream)
            track, offset = probe
            rate = int(track["sample_rate"])
            if not math.isfinite(offset) or rate <= 0:
                raise ValueError("Invalid source audio time base")
            cap = min(audio.MAX_AUDIO_SECONDS, (256 * 1024**2) // (4 * rate) - 1)
            native = audio.decode_audio(source, rate, stream=stream, channel=channel, max_seconds=cap)
            if not len(native):
                raise ValueError("Audio stream decoded to no samples")
            windows = list(_measure(native, rate, offset, track.get("codec_name")))
            del native
            pcm = audio.decode_audio(source, stream=stream, channel=channel, max_seconds=cap)
            if abs(len(pcm) / audio.AUDIO_SAMPLE_RATE - (windows[-1]["end"] - offset)) > 0.001:
                raise ValueError("Native and Whisper audio durations differ")
            transcript = _transcribe(pcm, language)
            words = transcript.pop("words", [])
            for segment in transcript["segments"]:
                segment.pop("words", None)
            for item in [*transcript["segments"], *words]:
                for field in ("start", "end"):
                    if field in item:
                        item[field] += offset
            transcript["words"] = words
            if signature != ma._source_file_signature(source):
                raise ValueError("Source changed during analysis")
            write_json_atomically(str(filename), dict(key=key, container_stream=track["index"],
                                  sample_rate_hz=rate, offset_seconds=offset,
                                  windows=windows, transcript=transcript), ensure_ascii=False, allow_nan=False)
            results.append(dict(channel=channel, success=True, cache_hit=False))
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            results.append(dict(channel=channel, success=False, error=str(exc)))
    return dict(success=all(r["success"] for r in results), clip_uuid=clip["clip_uuid"], channels=results)


def _read_report(filename):
    try:
        report = json.loads(filename.read_text(encoding="utf-8"))
        if (isinstance(report, dict) and isinstance(report.get("key"), dict)
                and isinstance(report.get("transcript"), dict)
                and {"words", "segments", "language"} <= report["transcript"].keys()
                and isinstance(report.get("windows"), list) and report["windows"]):
            return report
    except (ValueError, OSError):
        pass
    return None


def query(clip, path, channels, stream, start, end):
    signature = ma._source_file_signature(clip["file_path"])
    results = []
    for channel in channels:
        report = _read_report(path / f"stream_{stream}_channel_{channel}.json")
        if not report:
            results.append(dict(channel=channel, status="missing_or_unreadable"))
            continue
        key = report["key"]
        if (key.get("source") != signature or key.get("version") != VERSION
                or key.get("clip_uuid") != clip["clip_uuid"]
                or key.get("stream") != stream or key.get("channel") != channel):
            results.append(dict(channel=channel, status="stale"))
            continue
        def overlap(item):
            return item.get("start", math.inf) < end and item.get("end", -math.inf) > start

        transcript = report["transcript"]
        words = [item for item in transcript["words"] if overlap(item)]
        probabilities = [word["probability"] for word in words if "probability" in word]
        windows = [window for window in report["windows"] if overlap(window)]
        results.append(dict(channel=channel, status="ready" if windows else "outside_audio",
                            windows=windows, offset_seconds=report.get("offset_seconds"),
                            language=transcript["language"], words=words,
                            word_probability_mean=sum(probabilities) / len(probabilities) if probabilities else None,
                            segments=[item for item in transcript["segments"] if overlap(item)] if not words else []))
    return dict(success=all(r["status"] == "ready" for r in results), clip_uuid=clip["clip_uuid"],
                clip_name=clip["clip_name"], audio_stream_index=stream,
                start_seconds=start, end_seconds=end, channels=results)


def handle(action, project_root, clip_ref, params, *, clip=None):
    try:
        channels = params.get("audio_channels", [0, 1])
        stream = params.get("audio_stream_index", 0)
        if (type(stream) is not int or stream < 0 or not isinstance(channels, list)
                or not channels or any(type(c) is not int or c not in (0, 1) for c in channels)
                or len(set(channels)) != len(channels)):
            raise ValueError("Use a nonnegative audio_stream_index and audio_channels [0], [1] or [0, 1]")
        clip = clip or resolve_clip(project_root, clip_ref)
        parent = Path(project_root).resolve() / "clips" / clip["clip_dir"]
        path = parent / "audio_channels"
        if not parent.is_dir() or not is_inside(project_root, str(path)) or path.resolve() != path:
            raise ValueError("Invalid clip analysis directory")
        if action == "strata_run":
            language, error = language_code(params.get("language"))
            force = params.get("force", False)
            if error or type(force) is not bool:
                raise ValueError(error or "force must be a boolean")
            return analyze(project_root, clip, path, channels, stream, language, force)
        start, end = float(params.get("start_seconds", 0)), float(params["end_seconds"])
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= start + 60):
            raise ValueError("Use a time range of up to 60 seconds with 0 <= start_seconds < end_seconds")
        return query(clip, path, channels, stream, start, end)
    except (ValueError, RuntimeError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        return dict(success=False, error=str(exc))
