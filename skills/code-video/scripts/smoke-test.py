#!/usr/bin/env python3
"""Bounded offline media smoke; every generated asset lives in an owned temp directory."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import wave


def invoke(command, expected=0, evidence=None):
    result = subprocess.run(command, text=True, capture_output=True, timeout=120)
    if (result.returncode == 0) != (expected == 0):
        raise RuntimeError(f"Unexpected status {result.returncode}: {result.stderr[-4000:]}")
    if evidence and evidence not in (result.stdout + result.stderr):
        raise RuntimeError(f"Expected failure evidence missing: {evidence}")
    return result


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", required=True)
    dependency = parser.add_mutually_exclusive_group(required=True)
    dependency.add_argument("--dependency-root")
    dependency.add_argument("--puppeteer-module")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    report = {"passed": False, "checks": [], "errors": [], "limits": [
        "Synthetic sine audio and a technical Canvas example, not creative quality validation.",
        "Three sampled seek times do not prove every time or every browser is deterministic."]}
    try:
        for tool in ("node", "python3", "ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise RuntimeError(f"{tool} required")
        with tempfile.TemporaryDirectory(prefix="code-video-smoke-") as directory:
            root = Path(directory)
            scene = root / "scene"
            scene.mkdir()
            studio = scene / "studio.html"
            template = (here.parent / "assets" / "canvas-starter" / "studio.html").read_text()
            studio.write_text(template)
            dependency_key = "--dependency-root" if args.dependency_root else "--puppeteer-module"
            dependency_value = args.dependency_root or args.puppeteer_module

            # 1) Audio-free keyframe inspection mode + layout overflow telemetry +canvas#film fallback
            kf_dir = root / "keyframes"
            film_studio = scene / "studio-film.html"
            film_studio.write_text(
                template.replace('id="out"', 'id="film"').replace('#out', '#film')
                .replace("960, time", "120, time")
            )
            kf_cmd = ["node", str(here / "render-canvas.mjs"), "--studio", str(film_studio),
                      "--keyframes", "0,0.4,1.6", "--out-dir", str(kf_dir), "--chrome", args.chrome,
                      dependency_key, dependency_value]
            kf_res = json.loads(invoke(kf_cmd).stdout)
            if len(kf_res["keyframes"]) != 3 or not kf_res["layout_warnings"]:
                raise RuntimeError("Keyframe mode failed to emit 3 PNGs or capture layout overflow telemetry")
            invoke(kf_cmd, expected=1, evidence="Keyframe output already exists")
            report["checks"].append({
                "keyframes_and_layout_telemetry": {
                    "count": len(kf_res["keyframes"]),
                    "warnings_captured": len(kf_res["layout_warnings"]),
                }
            })

            plan_path = scene / "plan.json"
            plan = json.loads((here.parent / "assets" / "canvas-starter" / "plan.json").read_text())
            plan_path.write_text(json.dumps(plan))
            preview = ["node", str(here / "render-canvas.mjs"), "--studio", str(studio),
                       "--plan", str(plan_path), "--out-dir", str(root / "samples"),
                       "--chrome", args.chrome, dependency_key, dependency_value]
            samples = json.loads(invoke(preview).stdout)
            if not samples["review"]["passed"] or [s["time"] for s in samples["keyframes"]] != [0, 21/24, 2, 59/24]:
                raise RuntimeError("Unexpected plan-driven preview samples")
            extra = preview + ["--keyframes", "0.01,1.99,2.49", "--overwrite"]
            samples = json.loads(invoke(extra).stdout)
            if not samples["review"]["passed"] or [s["time"] for s in samples["keyframes"]] != [0, 21/24, 47/24, 2, 59/24]:
                raise RuntimeError("Extra samples must use the frame displayed at each time")
            invoke(preview + ["--keyframes", "2.5"], expected=1, evidence="Keyframe outside plan")
            report["checks"].append("sub-frame seeks match plan and exclude the end timestamp")
            plan["shots"][0]["cues"][1]["expect"]["width"] = 780
            plan_path.write_text(json.dumps(plan))
            preview[preview.index("--out-dir") + 1] = str(root / "failed-preview")
            failed = json.loads(invoke(preview, expected=1).stdout)
            mismatch = any(i["frame"] == 48 and i["code"] == "state-mismatch" for i in failed["review"]["issues"])
            if failed["passed"] or not mismatch or not Path(failed["keyframes"][2]["file"]).is_file():
                raise RuntimeError("Critic must reject cue mismatch and preserve preview evidence")
            report["checks"].append("planned sampling, cue failure and retained PNGs")

            # 2) Full render, multi-worker parity, chapters, and transcript reconciliation
            audio = root / "tone.wav"
            with wave.open(str(audio), "wb") as wav:
                wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(b"".join(struct.pack("<h", int(5000 * math.sin(2 * math.pi * 440 * i / 48000)))
                                         for i in range(38400)))
            chapters = root / "chapters.ffmeta"
            chapters.write_text(
                ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=400\ntitle=Part 1\n"
                "[CHAPTER]\nTIMEBASE=1/1000\nSTART=400\nEND=833\ntitle=Part 2\n",
                encoding="utf-8",
            )
            out = root / "result.mp4"
            command = ["node", str(here / "render-canvas.mjs"), "--studio", str(studio),
                       "--audio", str(audio), "--out", str(out), "--fps", "12", "--workers", "2",
                       "--chapters", str(chapters), "--chrome", args.chrome,
                       dependency_key, dependency_value]
            guarded = command + ["--plan", str(plan_path)]
            invoke(guarded, expected=1, evidence="fps must match plan")
            plan.update(fps=12, frames=10)
            shot = plan["shots"][0]
            shot["end"] = 10
            shot["cues"] = shot["cues"][:1]
            plan_path.write_text(json.dumps(plan))
            checked = json.loads(invoke(guarded).stdout)
            if checked["review"]["checkedFrames"] != 10:
                raise RuntimeError("Not all frames reviewed")
            baseline = digest(out)
            # Frame 7 is not a preview sample. It must still block publication.
            studio.write_text(template.replace("drawFrame(time);", """drawFrame(time);
              if (Math.round(time * 12) === 7) window.__frameEvidence.objects.bar[0] = -10;"""))
            rejected = invoke(guarded + ["--overwrite"], expected=1, evidence="Scene review failed")
            if not json.loads(rejected.stdout)["review"]["issues"] or digest(out) != baseline:
                raise RuntimeError("Failed review must preserve previously verified output")
            studio.write_text(template)
            out.unlink()
            report["checks"].append("planned full export, unsampled overflow and atomic rejection")
            result = json.loads(invoke(command).stdout)
            report["checks"].append({"render_and_full_decode": result["verification"],
                                     "workers": result["workers"],
                                     "sampled_seek": result["seek_checks"]})

            expected_txt = root / "expected.txt"
            good_asr = root / "good-asr.txt"
            bad_asr = root / "bad-asr.txt"
            expected_txt.write_text("单卡显存锁死主干，主机内存常驻记忆表，零读盘零漏字。\n", encoding="utf-8")
            good_asr.write_text("单卡显存锁死主干 主机内存常驻记忆表 零读盘零漏字\n", encoding="utf-8")
            bad_asr.write_text("只剩最后半句零漏字\n", encoding="utf-8")
            verified_extra = json.loads(invoke([
                "python3", str(here / "verify-video.py"), str(out),
                "--expect-chapters", "2",
                "--transcript-file", str(good_asr),
                "--expected-text-file", str(expected_txt),
            ]).stdout)
            if not (verified_extra["checks"].get("chapters_valid") and verified_extra["checks"].get("transcript_coverage")):
                raise RuntimeError("Chapter or transcript reconciliation check failed")
            invoke([
                "python3", str(here / "verify-video.py"), str(out),
                "--transcript-file", str(bad_asr),
                "--expected-text-file", str(expected_txt),
            ], expected=1, evidence="transcript coverage")
            invoke([
                "python3", str(here / "verify-video.py"), str(out),
                "--expect-chapters", "5",
            ], expected=1, evidence="chapters: expected 5")
            report["checks"].append("chapter metadata and ASR transcript recall gates verified")

            aligned_audio = root / "frame-aligned.wav"
            with wave.open(str(aligned_audio), "wb") as wav:
                wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(b"".join(struct.pack("<h", int(5000 * math.sin(2 * math.pi * 440 * i / 48000)))
                                         for i in range(8000)))
            aligned_command = ["node", str(here / "render-canvas.mjs"), "--studio", str(studio),
                               "--audio", str(aligned_audio), "--out", str(root / "frame-aligned.mp4"),
                               "--fps", "24", "--chrome", args.chrome, dependency_key, dependency_value]
            aligned = json.loads(invoke(aligned_command).stdout)
            if aligned["verification"]["observed"]["frames"] != 4 or result["verification"]["observed"]["frames"] != 10:
                raise RuntimeError("PCM frame ceiling does not preserve aligned/partial-frame sample counts")
            report["checks"].append({"exact_pcm_frame_ceiling": {
                "samples": 8000, "sample_rate": 48000, "fps": 24, "expected_frames": 4,
                "verification": aligned["verification"], "baseline_0_8s_12fps_frames": 10}})
            original = digest(out)
            alias_directory = root / "output-alias"
            alias_directory.symlink_to(root, target_is_directory=True)
            source_overlap = list(command)
            source_overlap[source_overlap.index("--audio") + 1] = str(out)
            source_overlap[source_overlap.index("--out") + 1] = str(alias_directory / out.name)
            invoke(source_overlap + ["--overwrite"], expected=1,
                   evidence="Output must be different from source audio and HTML")
            if digest(out) != original:
                raise RuntimeError("Parent directory alias overwrote source media")
            report["checks"].append("symlink parent output alias rejected; original source MP4 SHA preserved")
            symlink = root / "report-symlink.json"
            hardlink = root / "report-hardlink.json"
            symlink.symlink_to(out)
            os.link(out, hardlink)
            for target in (out, symlink, hardlink):
                invoke(["python3", str(here / "verify-video.py"), str(out), "--report", str(target)],
                       expected=1, evidence="report target overlaps input video")
                if digest(out) != original or digest(target) != original:
                    raise RuntimeError("Overlapping report target changed video data")
            if not symlink.is_symlink() or not hardlink.samefile(out):
                raise RuntimeError("Overlapping report aliases were modified")
            report["checks"].append("same-path, symlink and hardlink report collisions rejected without changes")
            invoke(command, expected=1, evidence="Output already exists")
            if digest(out) != original:
                raise RuntimeError("Existing output changed without overwrite")
            report["checks"].append("existing output protected")
            studio.write_text(template.replace("</html>", '<script src="missing-local-asset.js"></script></html>'))
            invoke(command + ["--overwrite"], expected=1, evidence="missing-local-asset.js")
            if digest(out) != original:
                raise RuntimeError("Failed overwrite changed accepted movie")
            report["checks"].append("missing resource rejected; failed overwrite preserves movie")
            studio.write_text(template.replace("</html>", '<script src="https://invalid.example/blocked.js"></script></html>'))
            invoke(command + ["--overwrite"], expected=1, evidence="External browser resource blocked")
            if digest(out) != original:
                raise RuntimeError("External request failure changed accepted movie")
            report["checks"].append("external browser resource blocked")
            studio.write_text(template)
            invoke(command + ["--overwrite", "--duration", "3"], expected=1, evidence="more than one frame")
            if digest(out) != original:
                raise RuntimeError("Duration mismatch changed accepted movie")
            report["checks"].append("duration mismatch rejected")
            studio.write_text(template.replace("</html>", '<script>window.renderAt = () => new Promise(() => {});</script></html>'))
            invoke(command + ["--overwrite", "--ready-timeout", "2000"], expected=1, evidence="renderAt(0) timed out")
            if digest(out) != original:
                raise RuntimeError("Render timeout changed accepted movie")
            report["checks"].append("unresolved render promise times out and preserves movie")
            studio.write_text(template)
            invoke(["python3", str(here / "verify-video.py"), str(out), "--frames", "999"], expected=1, evidence="frames: expected 999")
            report["checks"].append("wrong expected frame count rejected")
            invoke(command + ["--overwrite", "--width", "720", "--height", "1280"], expected=1,
                   evidence="Canvas intrinsic dimensions must match")
            report["checks"].append("wrong requested dimensions rejected")
            (root / "local-resource.js").write_text("window.localResourceLoaded = true;\n")
            studio.write_text(template.replace("</html>", '<script src="../local-resource.js"></script></html>'))
            invoke(command + ["--overwrite"], expected=1, evidence="local-resource.js")
            invoke(command + ["--overwrite", "--resource-root", str(root)])
            report["checks"].append("parent resource requires explicit resource root; declared root works")
            studio.write_text(template)
            silent = root / "silent.wav"
            with wave.open(str(silent), "wb") as wav:
                wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(76800))
            silent_command = list(command)
            silent_command[silent_command.index("--audio") + 1] = str(silent)
            silent_command[silent_command.index("--out") + 1] = str(root / "silent.mp4")
            invoke(silent_command, expected=1, evidence="audio is silent")
            if (root / "silent.mp4").exists():
                raise RuntimeError("Failed silent-audio verification published movie")
            invoke(silent_command + ["--allow-silent-audio"])
            report["checks"].append("silent audio rejected by default; explicit permission works")
            overlay = root / "overlay.mov"
            overlay_html = scene / "overlay.html"
            overlay_html.write_text('<!doctype html><style>body {margin:0}</style><div style="width:32px;height:32px;background:red"></div>')
            dom = ["node", str(here / "render-dom-prores.mjs"), "--html", str(overlay_html),
                   "--out", str(overlay), "--duration", "0.5", "--fps", "8", "--width", "128", "--height", "72",
                   "--chrome", args.chrome, dependency_key, dependency_value]
            result = json.loads(invoke(dom).stdout)
            if not result["alpha"] or result["frames"] != 4:
                raise RuntimeError("Expected four ProRes 4444 frames with alpha")
            original = digest(overlay)
            overlay_html.write_text('<!doctype html><script>throw new Error("broken overlay")</script>')
            invoke(dom + ["--overwrite"], expected=1, evidence="broken overlay")
            if digest(overlay) != original or list(root.glob(".dom-render-*")):
                raise RuntimeError("Failed DOM render modified the previous overlay or left temporary data")
            report["checks"].append("ProRes alpha and preservation of existing output on page error")
            if list(root.glob(".code-video-*")) or list(kf_dir.glob(".code-video-*")):
                raise RuntimeError("Owned temporary render directory left behind")
            report["checks"].append("owned render temporary directories cleaned")
            report["passed"] = True
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["errors"].append(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
