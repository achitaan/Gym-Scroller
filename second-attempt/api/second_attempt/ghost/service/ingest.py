"""Untrusted upload -> the served mp4.

The served file is what the browser plays AND what tracking reads, so frame i / PTS agree everywhere.
Containers and codecs are allow-listed: playlist-like formats (hls, concat, dash, sdp) could otherwise make
ffmpeg open other local files or URLs.
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from second_attempt.ghost.service.errors import ServiceError

log = logging.getLogger(__name__)

FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts"
CODECS = {"h264", "hevc", "av1", "vp8", "vp9", "mpeg4", "mjpeg", "prores", "mpeg2video", "h263"}
SAFE_INPUT = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS]
HDR_TRANSFERS = {"arib-std-b67", "smpte2084"}
LONG_SIDE = 1280
MAX_SOURCE_SIDE = 8192
MAX_FPS = 60  # slow-motion clips are thinned, never retimed
GOP = 10
MIN_FRAMES = 10
MIN_SIDE = 64
MAX_ASPECT = 8  # as displayed, after non-square pixels are applied


@dataclass(frozen=True)
class Probe:
    width: int
    height: int
    codec: str
    fps: float
    duration_s: float | None  # longest declared, for limits
    playable_s: float | None  # what the picture should cover, for damage checks
    transfer: str | None
    sar: float


def _bad(code: str, message: str, status: int = 422) -> ServiceError:
    return ServiceError(status, code, message)


def _ratio(text: str | None, sep: str) -> float:
    try:
        a, b = (text or "").split(sep)
        return float(a) / float(b)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _ffprobe(path: Path, *args: str, timeout: float = 30) -> dict:
    cmd = ["ffprobe", "-v", "error", *SAFE_INPUT, *args, "-of", "json", "-i", f"file:{path}"]
    out = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
    if out.returncode != 0:
        log.info("ffprobe rejected a file: %s", out.stderr[-500:].decode("utf8", "replace"))
        raise ValueError("ffprobe failed")
    return json.loads(out.stdout)


def probe(path: Path, *, max_duration_s: float) -> Probe:
    """Decide from the bytes alone whether this is a video we accept."""
    not_video = _bad(
        "not_a_video", "This file is not a video we can read. Use MP4, MOV, WebM, MKV or AVI.", 415
    )
    try:
        info = _ffprobe(
            path,
            "-show_entries",
            "format=duration,format_name:stream=codec_type,codec_name,width,"
            "height,avg_frame_rate,r_frame_rate,sample_aspect_ratio,color_transfer,duration"
            ":stream_disposition=attached_pic",
            "-show_format",
            "-show_streams",
        )
    except subprocess.TimeoutExpired:
        raise _bad("unreadable", "Reading this video took too long. Try exporting it again as MP4.") from None
    except (ValueError, OSError):
        raise not_video from None
    videos = [
        s
        for s in info.get("streams", [])
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
    ]
    if not videos:
        raise not_video
    s = videos[0]
    if s.get("codec_name") not in CODECS:
        raise _bad(
            "unsupported_codec", "This video uses a codec we do not support. Export it as H.264 or HEVC.", 415
        )
    w, h = int(s.get("width") or 0), int(s.get("height") or 0)
    sar = _ratio(s.get("sample_aspect_ratio"), ":") or 1.0
    shown = w * sar
    if (
        min(w, h) < MIN_SIDE
        or max(w, h, shown) > MAX_SOURCE_SIDE
        or not 1 / MAX_ASPECT <= shown / h <= MAX_ASPECT
    ):
        raise _bad("bad_dimensions", f"The picture size {shown:.0f} x {h} is outside what we support.")
    durations = [float(d) for d in (info.get("format", {}).get("duration"), s.get("duration")) if d]
    duration = max(durations) if durations else None
    if duration is not None and duration > max_duration_s:
        raise _too_long(duration, max_duration_s)
    # The movie duration honours trims (edit lists); the stream's own may be shorter when sound runs longer.
    start = max(float(info.get("format", {}).get("start_time") or 0), 0.0)
    playable = min(durations) - start if durations else None
    fps = _ratio(s.get("avg_frame_rate"), "/") or _ratio(s.get("r_frame_rate"), "/")
    return Probe(
        w,
        h,
        s["codec_name"],
        fps,
        duration,
        playable,
        s.get("color_transfer"),
        sar,
    )


def _too_long(duration: float, limit: float) -> ServiceError:
    return _bad(
        "too_long",
        f"This clip is {duration:.0f} s long; the limit is {limit:.0f} s. "
        "Trim it to the set you want to compare.",
    )


def _filters(p: Probe) -> str:
    f = []
    if p.fps > MAX_FPS * 1.04:
        f.append(f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{0.93 / MAX_FPS:.6f})'")
    f.append("setpts=PTS-STARTPTS")
    if abs(p.sar - 1) > 1e-3:
        f.append("scale='trunc(iw*sar/2)*2':ih")
    f.append(
        f"scale=w='min({LONG_SIDE},iw)':h='min({LONG_SIDE},ih)'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2"
    )
    if p.transfer in HDR_TRANSFERS:
        f.append(
            "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv"
        )
    f += ["setsar=1", "format=yuv420p"]
    return ",".join(f)


def run_ffmpeg(args: list[str], *, timeout: float, tick: Callable[[float], None] | None = None) -> None:
    """``tick`` gets the output time in seconds a few times per second; it may raise to abort."""
    with tempfile.TemporaryFile() as err, tempfile.NamedTemporaryFile() as prog:
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-progress",
            f"file:{prog.name}",
            *args,
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    code = proc.wait(0.2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if time.monotonic() > deadline:
                    raise _bad(
                        "timeout", "Converting this video took too long. Try a shorter or smaller clip."
                    )
                if tick:
                    with open(prog.name, "rb") as f:
                        f.seek(max(0, f.seek(0, 2) - 1000))
                        times = [ln[12:] for ln in f.read().split(b"\n") if ln.startswith(b"out_time_us=")]
                    tick(int(times[-1]) / 1e6 if times and times[-1].isdigit() else 0.0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if code != 0:
            err.seek(0)
            log.warning("ffmpeg failed (%s): %s", code, err.read()[-1500:].decode("utf8", "replace"))
            raise _bad(
                "unreadable", "This video could not be decoded. It may be damaged; try exporting it again."
            )


def served_pts(path: Path) -> list[float]:
    """PTS of every frame of a served file. It has no B-frames, so packets are frames in order."""
    info = _ffprobe(path, "-select_streams", "v:0", "-show_entries", "packet=pts_time", timeout=60)
    return [float(p["pts_time"]) for p in info["packets"]]


def normalise(
    src: Path, dst: Path, *, max_duration_s: float, tick: Callable[[float], None] | None = None
) -> list[float]:
    """Write the served mp4 and return its frame timestamps (first is 0, strictly increasing)."""
    p = probe(src, max_duration_s=max_duration_s)
    total = p.duration_s or max_duration_s
    tmp = dst.with_name("encoding.tmp.mp4")
    try:
        run_ffmpeg(
            [
                *SAFE_INPUT,
                "-threads",
                "2",
                "-i",
                f"file:{src}",
                "-map",
                "0:V:0",
                "-an",
                "-sn",
                "-dn",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-vf",
                _filters(p),
                # A container can lie about its duration, so cap the output just above the limit too.
                "-t",
                f"{max_duration_s + 1:.3f}",
                "-fps_mode",
                "passthrough",
                "-enc_time_base",
                "1:90000",
                "-video_track_timescale",
                "90000",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-threads",
                "2",
                "-g",
                str(GOP),
                "-keyint_min",
                "1",
                "-sc_threshold",
                "0",
                "-bf",
                "0",
                "-fflags",
                "+bitexact",
                "-flags:v",
                "+bitexact",
                "-movflags",
                "+faststart",
                "-f",
                "mp4",
                f"file:{tmp}",
            ],
            timeout=600,
            tick=(lambda s: tick(min(s / total, 1.0))) if tick else None,
        )
        try:
            pts = served_pts(tmp)
        except (ValueError, KeyError, subprocess.TimeoutExpired):
            pts = []
        if len(pts) < MIN_FRAMES:
            raise _bad(
                "too_short", "This clip has almost no readable frames. Film the whole rep and try again."
            )
        if pts[-1] > max_duration_s + 0.5:
            raise _too_long(pts[-1], max_duration_s)
        covered = pts[-1] + pts[1] - pts[0]
        if p.playable_s and covered < p.playable_s - max(0.5, 0.1 * p.playable_s):
            read = f"Only {covered:.1f} s of this {p.playable_s:.1f} s video could be read."
            raise _bad("incomplete", read + " The file is damaged or incomplete; copy or export it again.")
        if abs(pts[0]) > 1e-4 or any(b <= a for a, b in zip(pts, pts[1:], strict=False)):
            raise _bad("bad_timestamps", "The timestamps in this video are broken. Export it again as MP4.")
        tmp.replace(dst)
        return pts
    finally:
        tmp.unlink(missing_ok=True)


def poster(video: Path, dst: Path, at_s: float) -> None:
    tmp = dst.with_name("poster.tmp.jpg")
    try:
        run_ffmpeg(
            [
                *SAFE_INPUT,
                "-ss",
                f"{at_s:.3f}",
                "-i",
                f"file:{video}",
                "-frames:v",
                "1",
                "-vf",
                "scale=w='min(640,iw)':h='min(640,ih)':force_original_aspect_ratio=decrease",
                "-map_metadata",
                "-1",
                "-q:v",
                "4",
                "-update",
                "1",
                "-f",
                "image2",
                f"file:{tmp}",
            ],
            timeout=30,
        )
        if tmp.exists():
            tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)
