import asyncio
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from src import server
from src.utils import analysis_store, channel_audio, strata_analyzers, timeline_brain_db
from tests.test_strata import make_report


@unittest.skipUnless(strata_analyzers.capabilities()["ffmpeg"]["available"]
                     and strata_analyzers._np is not None, "needs FFmpeg and NumPy")
class ChannelAudioTest(unittest.TestCase):
    def test_isolated_channels_cache_and_query(self):
        np = strata_analyzers._np
        with tempfile.TemporaryDirectory() as tmp:
            try:
                self._exercise(Path(tmp), np)
            finally:
                timeline_brain_db.close_all()

    def _exercise(self, tmp, np):
        source = tmp / "source"
        source.mkdir()
        media = source / "stereo.wav"
        t = np.arange(48000) / 48000
        stereo = np.column_stack((4096 * np.sin(2 * np.pi * 400 * t),
                                  16384 * np.sin(2 * np.pi * 1000 * t)))
        with wave.open(str(media), "wb") as wav:
            wav.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            wav.writeframes(stereo.astype("<i2").tobytes())
        root = tmp / "project"
        clip_dir = root / "clips" / "test"
        clip_dir.mkdir(parents=True)
        report = make_report()
        report["clip"]["file_path"] = str(media)
        clip = analysis_store.ingest_report(str(root), report, clip_dir="test")
        mono = clip_dir / "transcript.json"
        mono.write_bytes(b'{"text":"existing mono"}')
        params = dict(project_root=str(root), clip_uuid=clip["clip_uuid"], audio_channels=[0, 1])
        seen = []

        def transcribe(pcm, language):
            name = "left" if np.argmax(np.abs(np.fft.rfft(pcm))) == 400 else "right"
            seen.append(name)
            return dict(language="en", segments=[], words=[dict(word=name, start=0.1, end=0.6, probability=0.9)])

        def call(action, **extra):
            return asyncio.run(server.media_analysis(action, {**params, **extra}))

        with patch.object(channel_audio, "_transcribe", side_effect=transcribe), patch.object(
            timeline_brain_db, "connect", side_effect=AssertionError("unexpected writable index")
        ):
            result = call("strata_run", analyzers=["channel_audio"])
            self.assertTrue(result["success"], result)
            self.assertEqual(seen, ["left", "right"])
            cached = call("strata_run", analyzers=["channel_audio"])
            self.assertTrue(all(row["cache_hit"] for row in cached["channels"]), cached)
            (clip_dir / "audio_channels" / "stream_0_channel_1.json").unlink()
            self.assertTrue(call("strata_run", analyzers=["channel_audio"])["success"])
            self.assertEqual(seen, ["left", "right", "right"])
            result = call("strata_query", start_seconds=0.25, end_seconds=0.75)
            self.assertTrue(result["success"], result)
            left, right = result["channels"]
            self.assertEqual([left["words"][0]["word"], right["words"][0]["word"]], ["left", "right"])
            self.assertAlmostEqual(left["windows"][0]["rms_dbfs"], -21.07, places=1)
            self.assertAlmostEqual(right["windows"][0]["rms_dbfs"], -9.03, places=1)
            self.assertFalse(call("strata_run", analyzers=["prosody"]).get("success", False))
            self.assertFalse(call("strata_run", analyzers=["channel_audio"], audio_stream_index=4)["success"])
            info = {"index": 0, "sample_rate": "48000", "codec_name": "pcm_s16le"}
            with patch.object(channel_audio, "_probe", return_value=(info, 0.75)):
                self.assertTrue(call("strata_run", analyzers=["channel_audio"], force=True)["success"])
            shifted = call("strata_query", start_seconds=0.8, end_seconds=1.1)
            self.assertTrue(shifted["success"], shifted)
            self.assertAlmostEqual(shifted["channels"][0]["words"][0]["start"], 0.85)
            self.assertEqual(shifted["channels"][0]["windows"][0]["start"], 0.75)
        self.assertEqual(mono.read_bytes(), b'{"text":"existing mono"}')
