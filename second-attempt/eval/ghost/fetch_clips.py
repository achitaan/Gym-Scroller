#!/usr/bin/env python3
"""Fetch the public source videos at pinned commits and cut the evaluation clips.

Footage stays OUTSIDE the repository (default ~/ghost-eval-data or $GHOST_EVAL_DATA). Most sources have no
licence: use them for local evaluation only and do not redistribute. Only git blobs are read; nothing from
the downloaded repositories is executed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

NOLIC = "none stated (all rights reserved; local evaluation only)"
R = {
    "amadeu01": ("amadeu01/image-tracker", "MIT (repository)"),
    "ojas": ("OjasDeshmukh/powerlifting-bar-velocity-engine", NOLIC),
    "persheshow": ("Persheshow/pose-powerlifting-analyzer", NOLIC),
    "neython": ("NeythonLecStreitz/BarbellTrackingCode", NOLIC),
    "03y": ("03y/pose-estimation-for-powerlifting", NOLIC),
    "bartrace": ("DaveBergstein/BarTrace", "MIT (repository)"),
    "marticles": ("Marticles/barbell-path-tracker", "MIT (repository; the footage itself is third-party)"),
}
WA = "test_videos/WhatsApp Video 2026-07-"
# clip name: (source, path, start_s, duration_s, lift)
CLIPS = {
    "amadeu_squat_a": ("amadeu01", WA + "08 at 22.56.32.mp4", 16.5, 7.5, "squat"),
    "amadeu_squat_fail": ("amadeu01", WA + "08 at 22.56.32.mp4", 40.0, 8.0, "squat"),
    "amadeu_squat_b": ("amadeu01", WA + "08 at 22.55.51.mp4", 9.0, 8.0, "squat"),
    "neython_squat": ("neython", "neython_test_squat.MOV", 4.5, 6.0, "squat"),
    "ojas_deadlift_285": ("ojas", "videos/285.mp4", 0.0, 5.6, "deadlift"),
    "ojas_deadlift_275": ("ojas", "videos/275.mp4", 7.6, 4.4, "deadlift"),
    "ojas_deadlift_handheld": ("ojas", "test_lift.mp4", 0.0, 2.8, "deadlift"),
    "persheshow_deadlift": ("persheshow", "public/assets/DeadliftDemo.mp4", 8.0, 8.0, "deadlift"),
    "03y_bench": ("03y", "input_data/bench_jb.mp4", 1.0, 8.0, "bench"),
    "03y_squat_oblique": ("03y", "input_data/squat4.mp4", 0.0, 5.0, "squat"),
    "bartrace_pull": ("bartrace", "tests/RandyShort.mp4", 0.0, 1.0, "deadlift"),
    "marticles_squat": ("marticles", "Video/LuXiaojun.mp4", 0.0, 7.0, "squat"),
}
COMMITS = {
    "amadeu01": "d95a64867a68d61279091d8377d81fbd0b63d26d",
    "ojas": "c5a287f93f4dfce47a725843bccc4def2354ba23",
    "persheshow": "7fbf435bce26a55c9b9a5345225f2bea8b6d7066",
    "neython": "dcf717db235354134044fbd32c16867100a05800",
    "03y": "aafe6c09a4e9e36c2a99f1c9705704a91927d892",
    "bartrace": "b07b578963e47c37b44a6543f106d1ed4e268f43",
    "marticles": "501daea5c0666b3564fadbbebb51e6f6ac0b2428",
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--root", type=Path, default=Path(os.environ.get("GHOST_EVAL_DATA", Path.home() / "ghost-eval-data"))
    )
    root = ap.parse_args().root
    (root / "clips").mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
    rows = [
        "# Sources of the evaluation clips",
        "",
        "| clip | url | commit | file | cut | licence |",
        "|---|---|---|---|---|---|",
    ]
    for name, (src, rel, t0, dur, _) in CLIPS.items():
        repo, lic = R[src]
        sha = COMMITS[src]
        d = root / "src" / repo.replace("/", "__")
        out = root / "clips" / f"{name}.mp4"
        rows.append(f"| {name} | https://github.com/{repo} | {sha} | {rel} | {t0:g}-{t0 + dur:g} s | {lic} |")
        if out.exists():
            continue
        if not (d / rel).exists():
            d.mkdir(parents=True, exist_ok=True)
            if not (d / ".git").exists():
                subprocess.run(["git", "init", "-q", str(d)], check=True)
                subprocess.run(
                    ["git", "-C", str(d), "remote", "add", "origin", f"https://github.com/{repo}"], check=True
                )
            subprocess.run(
                ["git", "-C", str(d), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", sha],
                check=True,
                env=env,
            )
            subprocess.run(["git", "-C", str(d), "checkout", "-q", sha, "--", rel], check=True, env=env)
        # 30 fps constant rate, longest side at most 1280
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                str(t0),
                "-t",
                str(dur),
                "-i",
                str(d / rel),
                "-an",
                "-vf",
                "fps=30,scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))'",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-preset",
                "fast",
                "-g",
                "12",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(out),
            ],
            check=True,
        )
        print(out)
    (root / "SOURCES.md").write_text("\n".join(rows) + "\n")


if __name__ == "__main__":
    main()
