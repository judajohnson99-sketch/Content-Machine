#!/usr/bin/env python3
"""End-to-end tests for the video render pipeline.

Drives scripts/render.py through its CLI (the real entry point) against
the checked-in fixtures, then verifies the resulting MP4 with ffprobe.
Standard library only — run with:

    python3 -m unittest discover -s tests -v
"""
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
RENDER = ROOT / "scripts" / "render.py"
IMAGES = ROOT / "tests" / "fixtures" / "images"
AUDIO = ROOT / "tests" / "fixtures" / "audio" / "test_tone.wav"

# The fixture tone is 12s; rendering longer than this exercises looping.
AUDIO_FIXTURE_SECONDS = 12


def require_tool(name):
    path = shutil.which(name)
    if not path:
        raise unittest.SkipTest(f"{name} not found on PATH")
    return path


class RenderTestCase(unittest.TestCase):
    """Shared helpers for driving the renderer and probing its output."""

    @classmethod
    def setUpClass(cls):
        require_tool("ffmpeg")
        require_tool("ffprobe")
        if not RENDER.is_file():
            raise unittest.SkipTest(f"renderer not found: {RENDER}")
        if not IMAGES.is_dir() or not any(IMAGES.iterdir()):
            raise unittest.SkipTest(
                f"image fixtures missing: {IMAGES} "
                "(run: python3 scripts/make_test_fixtures.py)"
            )
        if not AUDIO.is_file():
            raise unittest.SkipTest(
                f"audio fixture missing: {AUDIO} "
                "(run: python3 scripts/make_test_fixtures.py)"
            )

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def spec(self, **overrides):
        """A small, fast baseline spec; override any field per test."""
        spec = {
            "width": 480,
            "height": 270,
            "fps": 24,
            "duration_seconds": 5,
            "images": {"source_dir": str(IMAGES), "seconds_per_image": 2.0},
            "audio": {"file": str(AUDIO)},
            "ken_burns": {"enabled": True, "zoom_start": 1.0, "zoom_end": 1.1},
            "crossfade": {"enabled": True, "duration_seconds": 0.5},
        }
        spec.update(overrides)
        return spec

    def render(self, spec, name="out.mp4", expect_success=True):
        """Run the renderer CLI; return (output_path, CompletedProcess)."""
        spec_path = self.tmp / f"{Path(name).stem}.json"
        out_path = self.tmp / name
        spec_path.write_text(json.dumps(spec))
        proc = subprocess.run(
            ["python3", str(RENDER), "--spec", str(spec_path), "--output", str(out_path)],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        if expect_success:
            self.assertEqual(
                proc.returncode, 0,
                f"render failed (exit {proc.returncode}).\nstderr:\n{proc.stderr}",
            )
        return out_path, proc

    def probe(self, path):
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True,
        )
        self.assertEqual(
            proc.returncode, 0,
            f"ffprobe could not read {path}.\nstderr:\n{proc.stderr}",
        )
        return json.loads(proc.stdout)

    def stream(self, probed, codec_type):
        for s in probed["streams"]:
            if s["codec_type"] == codec_type:
                return s
        self.fail(f"no {codec_type} stream found in output")

    def mean_volume_db(self, path, start, duration):
        """Mean dBFS over a segment, via ffmpeg's volumedetect filter."""
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-ss", str(start), "-t", str(duration),
             "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True,
        )
        for line in proc.stderr.splitlines():
            if "mean_volume:" in line:
                return float(line.split("mean_volume:")[1].strip().split()[0])
        self.fail(f"volumedetect produced no reading for {path}")


class TestRenderedOutput(RenderTestCase):

    def test_produces_youtube_ready_mp4(self):
        """The core contract: an H.264/AAC MP4 matching the requested spec."""
        spec = self.spec(width=640, height=360, fps=30, duration_seconds=6)
        out, _ = self.render(spec)

        self.assertTrue(out.is_file(), f"expected output MP4 at {out}")
        self.assertGreater(out.stat().st_size, 1024, "output MP4 is suspiciously small")

        probed = self.probe(out)
        video = self.stream(probed, "video")
        audio = self.stream(probed, "audio")

        self.assertAlmostEqual(
            float(probed["format"]["duration"]), 6.0, delta=0.1,
            msg="output duration does not match duration_seconds",
        )
        self.assertEqual(video["width"], 640, "output width does not match spec")
        self.assertEqual(video["height"], 360, "output height does not match spec")
        self.assertEqual(video["r_frame_rate"], "30/1", "output frame rate does not match spec")
        self.assertEqual(video["codec_name"], "h264", "video codec must be H.264 for YouTube")
        self.assertEqual(video["pix_fmt"], "yuv420p", "pixel format must be yuv420p for compatibility")
        self.assertEqual(audio["codec_name"], "aac", "audio codec must be AAC for YouTube")
        self.assertEqual(int(audio["sample_rate"]), 48000, "audio should be 48kHz")

    def test_moov_atom_precedes_mdat_for_streaming(self):
        """+faststart must actually move moov ahead of mdat."""
        out, _ = self.render(self.spec())
        order = []
        with open(out, "rb") as f:
            offset = 0
            while True:
                header = f.read(8)
                if len(header) < 8:
                    break
                size = struct.unpack(">I", header[:4])[0]
                order.append(header[4:8].decode("latin1"))
                if size == 1:
                    size = struct.unpack(">Q", f.read(8))[0]
                if size == 0:
                    break
                offset += size
                f.seek(offset)
        self.assertIn("moov", order, "MP4 has no moov atom")
        self.assertIn("mdat", order, "MP4 has no mdat atom")
        self.assertLess(
            order.index("moov"), order.index("mdat"),
            f"moov must precede mdat for progressive playback; got {order}",
        )

    def test_audio_loops_when_shorter_than_video(self):
        """Audio past the source file's end must be looped, not silence."""
        duration = AUDIO_FIXTURE_SECONDS + 8
        spec = self.spec(duration_seconds=duration, images={
            "source_dir": str(IMAGES), "seconds_per_image": 4.0,
        })
        out, _ = self.render(spec)

        within = self.mean_volume_db(out, start=1, duration=6)
        beyond = self.mean_volume_db(out, start=AUDIO_FIXTURE_SECONDS + 2, duration=5)

        self.assertGreater(
            beyond, -60.0,
            f"audio past {AUDIO_FIXTURE_SECONDS}s is effectively silent "
            f"({beyond} dB) — looping did not happen",
        )
        self.assertAlmostEqual(
            beyond, within, delta=3.0,
            msg=f"looped audio level ({beyond} dB) differs from source ({within} dB)",
        )

    def test_images_cycle_to_fill_requested_duration(self):
        """Fewer images than slots must repeat rather than truncate the video."""
        n_images = len(list(IMAGES.iterdir()))
        # Deliberately demand more slots than there are source images.
        duration = (n_images + 3) * 2
        spec = self.spec(duration_seconds=duration)
        out, proc = self.render(spec)

        probed = self.probe(out)
        self.assertAlmostEqual(
            float(probed["format"]["duration"]), float(duration), delta=0.1,
            msg="cycled render did not reach the requested duration",
        )
        self.assertIn("image slot", proc.stderr, "expected image-cycling to be logged")

    def test_render_is_deterministic(self):
        """Same spec and inputs must yield byte-identical output."""
        spec = self.spec()
        first, _ = self.render(spec, name="a.mp4")
        second, _ = self.render(spec, name="b.mp4")
        self.assertEqual(
            first.read_bytes(), second.read_bytes(),
            "two renders of the same spec produced different bytes",
        )

    def test_crossfade_disabled_still_renders(self):
        """The concat path (no crossfade) is a distinct branch; exercise it."""
        spec = self.spec(crossfade={"enabled": False})
        out, _ = self.render(spec)
        probed = self.probe(out)
        self.assertAlmostEqual(float(probed["format"]["duration"]), 5.0, delta=0.1)

    def test_single_image_renders(self):
        """One image means no transitions at all; must not fail."""
        single = self.tmp / "one_image"
        single.mkdir()
        shutil.copy(sorted(IMAGES.iterdir())[0], single)
        spec = self.spec(
            duration_seconds=3,
            images={"source_dir": str(single), "seconds_per_image": 3.0},
        )
        out, _ = self.render(spec)
        probed = self.probe(out)
        self.assertAlmostEqual(float(probed["format"]["duration"]), 3.0, delta=0.1)


class TestSpecValidation(RenderTestCase):

    def assertRejects(self, spec, *expected_fragments):
        out, proc = self.render(spec, expect_success=False)
        self.assertNotEqual(proc.returncode, 0, "invalid spec should exit non-zero")
        self.assertFalse(out.exists(), "no MP4 should be written for an invalid spec")
        for fragment in expected_fragments:
            self.assertIn(
                fragment, proc.stderr,
                f"expected error mentioning {fragment!r}.\nstderr:\n{proc.stderr}",
            )

    def test_reports_every_error_in_one_pass(self):
        """Validation should not stop at the first problem."""
        spec = self.spec(
            width=481,
            images={"source_dir": str(self.tmp / "nope"), "seconds_per_image": 2.0},
            audio={"file": str(self.tmp / "missing.wav")},
            crossfade={"enabled": True, "duration_seconds": 99},
        )
        self.assertRejects(spec, "width", "images.source_dir", "audio.file", "crossfade")

    def test_missing_audio_file_is_named(self):
        self.assertRejects(self.spec(audio={"file": "/nonexistent/track.wav"}),
                           "audio.file", "/nonexistent/track.wav")

    def test_empty_image_directory_is_rejected(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertRejects(
            self.spec(images={"source_dir": str(empty), "seconds_per_image": 2.0}),
            "No supported images",
        )

    def test_odd_dimensions_rejected_for_h264(self):
        self.assertRejects(self.spec(height=271), "height", "even")

    def test_crossfade_longer_than_image_duration_rejected(self):
        spec = self.spec(
            images={"source_dir": str(IMAGES), "seconds_per_image": 2.0},
            crossfade={"enabled": True, "duration_seconds": 2.0},
        )
        self.assertRejects(spec, "crossfade.duration_seconds")

    def test_excessive_image_slots_rejected_before_oom(self):
        """Too many concurrent inputs exhaust memory; fail readably, not by SIGKILL."""
        spec = self.spec(duration_seconds=720, images={
            "source_dir": str(IMAGES), "seconds_per_image": 25.0})
        out, proc = self.render(spec, name="toomany.mp4", expect_success=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("image slots", proc.stderr)
        self.assertIn("seconds_per_image", proc.stderr,
                      "the error should say how to fix it")
        self.assertFalse(out.exists())

    def test_slot_count_matches_the_renderer_maths(self):
        import render as render_mod
        # No crossfade: plain division.
        self.assertEqual(render_mod.required_image_slots(100, 10, 0), 10)
        # With crossfade each clip after the first advances by (clip - xfade).
        self.assertEqual(render_mod.required_image_slots(100, 10, 2), 13)
        # Never fewer than one slot.
        self.assertEqual(render_mod.required_image_slots(1, 600, 0), 1)

    def test_slot_limit_allows_a_normal_long_form_spec(self):
        """The guard must not block legitimate long ambient specs."""
        import render as render_mod
        slots = render_mod.required_image_slots(10800, 600, 4)
        self.assertLessEqual(slots, render_mod.MAX_IMAGE_SLOTS,
                             "a 3h ambient spec should still be renderable")

    def test_malformed_json_is_reported(self):
        bad = self.tmp / "bad.json"
        bad.write_text("{ not valid json")
        proc = subprocess.run(
            ["python3", str(RENDER), "--spec", str(bad)],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("not valid JSON", proc.stderr)

    def test_missing_spec_file_is_reported(self):
        proc = subprocess.run(
            ["python3", str(RENDER), "--spec", str(self.tmp / "absent.json")],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Spec file not found", proc.stderr)


class TestEditSpec(RenderTestCase):
    """The editor's two additions to a scene: a footage in-point and text."""

    def setUp(self):
        super().setUp()
        import render as render_mod
        self.render_mod = render_mod
        self.clip = self.tmp / "rgb.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=24:d=1",
             "-f", "lavfi", "-i", "color=c=green:s=160x90:r=24:d=1",
             "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=24:d=1",
             "-filter_complex", "[0][1][2]concat=n=3:v=1:a=0[v]", "-map", "[v]",
             "-pix_fmt", "yuv420p", str(self.clip)], check=True)
        self.still = sorted(IMAGES.glob("*.png"))[0]

    def scene_spec(self, scenes, duration=1.0):
        return {"width": 160, "height": 90, "fps": 24, "duration_seconds": duration,
                "audio": {"file": str(AUDIO)}, "scenes": scenes}

    def frame_rgb(self, video, seconds=0.0):
        out = self.tmp / "px.bin"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(seconds),
                        "-i", str(video), "-vf", "scale=1:1", "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", str(out)], check=True)
        return list(out.read_bytes())

    def frame_raw(self, video, seconds):
        out = self.tmp / f"raw{seconds}.bin"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(seconds),
                        "-i", str(video), "-frames:v", "1", "-f", "rawvideo",
                        "-pix_fmt", "gray", str(out)], check=True)
        return list(out.read_bytes())

    def frame_png(self, video, seconds):
        out = self.tmp / f"f{seconds}.png"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(seconds),
                        "-i", str(video), "-frames:v", "1", str(out)], check=True)
        return out.read_bytes()

    def validation_errors(self, scenes):
        try:
            self.render_mod.validate_and_normalize(self.scene_spec(scenes), self.tmp)
        except self.render_mod.SpecValidationError as e:
            return e.errors
        return []

    def test_footage_starts_at_its_in_point(self):
        base = {"scene_id": "s01", "image": str(self.clip), "media_kind": "video",
                "duration_seconds": 1.0, "transition": {"kind": "cut"}}
        untrimmed, _ = self.render(self.scene_spec([base]), "a.mp4")
        trimmed, _ = self.render(self.scene_spec([{**base, "trim_start_seconds": 1.0}]), "b.mp4")
        red, green = self.frame_rgb(untrimmed), self.frame_rgb(trimmed)
        self.assertGreater(red[0], 200)
        self.assertGreater(green[1], 100)
        self.assertLess(green[0], 50)

    def test_text_is_drawn_only_inside_its_window(self):
        scene = {"scene_id": "s01", "image": str(self.still), "duration_seconds": 1.0,
                 "transition": {"kind": "cut"}}
        plain, _ = self.render(self.scene_spec([scene]), "plain.mp4")
        texted, _ = self.render(self.scene_spec([{**scene, "text": {
            "content": "Rain on the glass", "start_seconds": 0.0, "end_seconds": 0.5}}]),
            "text.mp4")
        def difference(seconds):
            a, b = self.frame_raw(plain, seconds), self.frame_raw(texted, seconds)
            return sum(abs(x - y) for x, y in zip(a, b)) / len(a)

        # Separate encodes differ a little everywhere; drawn text differs a lot.
        inside, outside = difference(0.2), difference(0.8)
        self.assertGreater(inside, 1.0, "the text should be visible in its window")
        self.assertGreater(inside, outside * 4, (inside, outside))

    def test_filter_syntax_in_text_is_shown_not_run(self):
        scene = {"scene_id": "s01", "image": str(self.still), "duration_seconds": 1.0,
                 "transition": {"kind": "cut"},
                 "text": {"content": "50% off: %{pts} 'quoted' \\ back"}}
        out, _ = self.render(self.scene_spec([scene]), "odd.mp4")
        self.assertTrue(out.is_file())

    def test_a_trim_on_a_still_is_refused(self):
        errors = self.validation_errors([{"scene_id": "s01", "image": str(self.still),
                                          "duration_seconds": 1.0, "trim_start_seconds": 2}])
        self.assertTrue(any("only applies to footage" in e for e in errors), errors)

    def test_bad_text_is_refused_with_the_scene_named(self):
        base = {"scene_id": "s01", "image": str(self.still), "duration_seconds": 1.0}
        cases = {
            "non-empty": {"content": "  "},
            "position": {"content": "x", "position": "left"},
            "runs past": {"content": "x", "end_seconds": 5},
            "end after": {"content": "x", "start_seconds": 0.8, "end_seconds": 0.5},
            "characters": {"content": "x" * 300},
        }
        for needle, text in cases.items():
            errors = self.validation_errors([{**base, "text": text}])
            self.assertTrue(any(needle in e and "s01" in e for e in errors), (needle, errors))

    def test_text_is_refused_when_no_font_can_be_found(self):
        import os
        from unittest.mock import patch
        scene = {"scene_id": "s01", "image": str(self.still), "duration_seconds": 1.0,
                 "text": {"content": "hello"}}
        with patch.dict(os.environ, {"CM_FONT_FILE": str(self.tmp / "missing.ttf")}):
            errors = self.validation_errors([scene])
        self.assertTrue(any("text overlays cannot be drawn" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
