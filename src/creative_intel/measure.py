"""Measured reference labels: objective fingerprint features computed with deterministic tools.

Real ad creatives have no answer key. For the features that can be measured honestly we compute
reference values with ffmpeg, numpy, librosa and faster-whisper and evaluate the model fingerprint
against them (``evaluate.compare(measured_rows, model_rows)``). Every other feature gets no row
here, i.e. it stays "not yet evaluated".

=====================  ========  =================================================================
feature                media     method
=====================  ========  =================================================================
scene_cut_velocity     video     shot boundaries from frame differences (numpy on 96x54 frames):
                                 hard cuts at 30 fps + gradual transitions (dissolves, fades,
                                 wipes, animated graphic / title changes) at 10 fps; runtime / shots
dominant_color_tone    both      HSV pixel shares (``COLOR_FRAMES`` frames for video) + fixed rules
acoustic_energy        video     RMS loudness in dBFS mapped to 0-1 (signal level, not perceived
                                 intensity); tempo via librosa beat tracking (numpy onset
                                 autocorrelation fallback), null without a clear pulse
speech_rate            video     faster-whisper transcript: words / minutes of speech (segments
                                 plus pauses < 1 s); ``not_applicable`` when nobody speaks
=====================  ========  =================================================================

Rows follow ``taxonomy.FINGERPRINT_COLUMNS`` with ``source="measured"``, ``model`` = tool and
version, ``is_approximate=False``, ``prompt_version=None`` and ``evidence`` = how the value was
measured, key numbers included. ``confidence`` is 1.0, except ``acoustic_energy``: its tempo half
is only as reliable as the beat, so confidence follows the pulse clarity (``TEMPO_CONFIDENCE``).
Usage::

    rows = measure_creative("ad.mp4", "CR-0001", "video")
    rows, errors = measure_batch(manifest, path_of=lambda c: f"{VOLUME}/{c['file_name']}",
                                 details=details)   # details[cid]["transcript"], ["cuts"], ...
    t = transcribe("ad.mp4")                        # transcript only

Dependencies: ``numpy``, ``pillow``, ``imageio-ffmpeg`` (bundled ffmpeg, no ffprobe needed);
optional ``librosa`` (tempo) and ``faster-whisper`` (speech rate). Without librosa a numpy tempo
estimate is used; without faster-whisper ``speech_rate`` is skipped with a warning.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional, Union

import numpy as np

from . import taxonomy as tx

log = logging.getLogger(__name__)

METHOD_VERSION = "measure-v2"
MEASURABLE_FEATURES: tuple[str, ...] = (
    "scene_cut_velocity", "dominant_color_tone", "acoustic_energy", "speech_rate")

# --- scene cuts ------------------------------------------------------------------------------
# A shot boundary is a hard cut, or a gradual transition: dissolve, fade, wipe, animated graphic /
# title change. Every frame is reduced to (a) its luma layout, the 16x9 grid of block means minus
# the frame mean (brightness flicker cancels), and (b) a soft hue x saturation histogram (24 bins)
# plus 3 grey bins relative to the frame mean (colour composition, motion-tolerant). The distance
# of two frames is D = 4 * mean |layout difference| + histogram distance (half L1, 0-1); typical
# values: same static shot 0-0.05, in-shot motion 0.05-0.4, different shots 0.3-3.
# v1 used ffmpeg's scene score > 0.30 (hard cuts only) and under-counted real ads 2-6x.
# Thresholds were calibrated (development notes, not human labels) on frame strips of 11 real
# videos and kept exact on synthetic hard cuts, crossfades, wipes, flicker, pans and zooms.
# Known limits: large in-shot graphic changes (product supers, changing display digits) can count
# as gradual transitions; very fast intercutting (< 0.4 s shots) and low-contrast cuts in dark
# scenes can be missed; flat frames that differ only in brightness look alike (black is detected
# separately). On the calibration videos v2 still under-counts busy trailers by ~20%.
SCENE_FPS = 30.0           # analysis rate: frames are resampled to 30 fps and downscaled
SCENE_SIZE = (96, 54)       #   to 96x54 (area filter) before scoring
SCENE_GRID = (16, 9)        # luma layout grid (6x6-pixel blocks)
CUT_MIN = 0.28              # hard cut: D(previous frame, frame) >= CUT_MIN,
CUT_RATIO = 2.5             #   >= CUT_RATIO x the local median frame distance (+-1 s, floor 0.025)
CUT_PEAK = 1.2              #   >= CUT_PEAK x the distances of the 2 frame pairs either side,
CUT_SHARE, CUT_SPAN_S = 0.5, 0.2  # and >= CUT_SHARE x the change across +-CUT_SPAN_S (a single
#                             step inside a dissolve is a small share of the whole transition)
FLASH_S, FLASH_RHO = 0.3, 0.5   # a change that reverts within FLASH_S (some frame before matches
#                                 some frame after: D < FLASH_RHO x the jump) is a flash, not a cut
GRADUAL_STEP = 3            # gradual transitions are scored at 30 / 3 = 10 fps
GRADUAL_HALF_S = (0.2, 0.5, 1.0)  # window half-widths h: compare frames t - h and t + h ...
GRADUAL_MIN = 0.58          #   D(t - h, t + h) >= GRADUAL_MIN and >= GRADUAL_RATIO x the in-shot
GRADUAL_RATIO = 1.5         #   change over the same gap just before / after (floor 0.05): a pan
#                             or zoom changes steadily (ratio ~1), a dissolve changes once
GRADUAL_RETURN_S, GRADUAL_RHO = 0.5, 0.6  # flash test for gradual transitions (occlusions)
MIN_SHOT_S = 0.4            # boundaries closer than this merge (the stronger one wins)
BLACK_V = 0.10              # a frame whose 99.5th-percentile luma is below this is black
FADE_S = 0.7                # boundaries within FADE_S of a black run belong to the fade: fade-out +
#                             black + fade-in = one boundary; black leaders and tails = none
EDGE_S = 1.0                # first / last segments shorter than this are leaders / fade tails

# --- colour tone -----------------------------------------------------------------------------
COLOR_FRAMES = 24           # video: frames sampled at evenly spaced segment midpoints
COLOR_SIDE = 96             # every frame / image is resized to SIDE x SIDE (area-preserving)
DARK_V = 0.25               # pixel value (HSV V) below this is "dark"
NEUTRAL_S = 0.15            # saturation below this is achromatic (white / grey / black)
BEIGE_HUE = (20.0, 55.0)    # low-saturation light warm hues count as neutral (beige, cream, tan)
BEIGE_S, BEIGE_V = 0.35, 0.60
PASTEL_S, PASTEL_V = 0.45, 0.75  # light (V >= 0.75) and soft (S < 0.45) chromatic pixels
WARM_HUES = (65.0, 330.0)   # hue < 65 or >= 330 deg is warm (red, orange, yellow, pink); else cool
SATURATED_S = 0.40          # colored pixels this saturated take part in the multicolour test

# --- acoustic energy -------------------------------------------------------------------------
AUDIO_SR = 16000            # mono PCM; 16 kHz is what whisper expects, plenty for loudness/tempo
MAX_AUDIO_S = 600.0         # analyse at most the first 10 minutes
ENERGY_DB_RANGE = (-40.0, -8.0)  # RMS dBFS -> energy 0..1, linear in dB, clipped:
#   <= -40 dBFS (near silence, quiet room tone) = 0.0; -24 dBFS (calm voice / soft music) = 0.5;
#   >= -8 dBFS (loud, heavily compressed music master) = 1.0
SILENT_DBFS = -60.0         # peak below this = silent track: energy 0, bpm null, no speech
TEMPO_RANGE = (60.0, 200.0)
TEMPO_HOP = 256             # onset envelope frame rate = 16000 / 256 = 62.5 Hz
ONSET_BANDS = {"low": (0.0, 200.0), "mid": (200.0, 2000.0), "high": (2000.0, 1e9)}  # Hz
ONSET_FLOOR = 0.005         # mean onset strength below this = no onsets in the band (steady tone)
PULSE_CLARITY_MIN = 0.20    # bpm is null unless the best band's onset autocorrelation peak inside
#   TEMPO_RANGE reaches this (1.0 = perfectly periodic, ~0 = noise). Calibration: speech alone and
#   white noise <= 0.10; click tracks 0.9-1.0; drum + chord loops 0.75-0.9; the same loop 15 dB under
#   a voiceover 0.30 (low band). Non-percussive music (strings, solo piano) can fall below -> null.
TEMPO_CONFIDENCE = ((0.6, 1.0), (0.4, 0.75), (0.0, 0.5))  # row confidence by pulse clarity (first
#   (min clarity, confidence) that applies): a clear beat 1.0; a music bed under speech 0.5-0.75;
#   no clear beat (bpm null, maybe non-percussive music) 0.5; silence / no audio stays 1.0

# --- speech rate -----------------------------------------------------------------------------
WHISPER_MODEL = "base"      # faster-whisper size or a local CTranslate2 model directory
MIN_WORDS = 3               # fewer recognised words than this = no measurable speech
MAX_PAUSE_S = 1.0           # pauses shorter than this between segments count as speaking time


# =============================================================================================
# ffmpeg helpers and probe
# =============================================================================================
def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


@functools.lru_cache(maxsize=None)
def _ffmpeg_version() -> str:
    out = subprocess.run([_ffmpeg(), "-hide_banner", "-version"], capture_output=True, text=True)
    m = re.search(r"ffmpeg version (\S+)", out.stdout)
    return m.group(1) if m else "unknown"


def _run(cmd: list[str], timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


def probe(path: str) -> dict:
    """``{duration_s, width, height, has_audio}`` from ffmpeg's header dump (no ffprobe needed).

    ``duration_s`` is None for still images. Width and height are as displayed (rotation applied).
    """
    out = _run([_ffmpeg(), "-hide_banner", "-nostdin", "-i", path], timeout=60)
    err = out.stderr.decode(errors="replace")
    if "Invalid data found" in err or "No such file" in err or "Stream #" not in err:
        raise RuntimeError(f"ffmpeg cannot read {path}: {err.strip().splitlines()[-1] if err.strip() else ''}")
    duration = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        h, mi, s = m.groups()
        duration = int(h) * 3600 + int(mi) * 60 + float(s)
    width = height = None
    for line in err.splitlines():
        if re.search(r"Stream #\d+:\d+.*: Video:", line) and "attached pic" not in line:
            sm = re.search(r"[ ,](\d{2,5})x(\d{2,5})\b", line)
            if sm:
                width, height = int(sm.group(1)), int(sm.group(2))
                break
    if width and re.search(r"rotation of -?(90|270)\.", err):
        width, height = height, width
    return {
        "duration_s": duration,  # "Duration: N/A" for still images
        "width": width,
        "height": height,
        "has_audio": bool(re.search(r"Stream #\d+:\d+.*: Audio:", err)),
    }


# =============================================================================================
# Scene cut velocity
# =============================================================================================
def _frame_features(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per frame of uint8 RGB (k, h, w, 3): luma layout (k, 144), colour histogram (k, 27) and the
    99.5th-percentile luma (k,) used to recognise black frames."""
    x = rgb.astype(np.float32) / 255.0
    k, h, w, _ = x.shape
    y = x @ np.array([0.299, 0.587, 0.114], np.float32)
    gx, gy = SCENE_GRID
    by, bx = h // gy, w // gx
    blocks = y[:, : gy * by, : gx * bx].reshape(k, gy, by, gx, bx).mean(axis=(2, 4)).reshape(k, -1)
    layout = blocks - blocks.mean(axis=1, keepdims=True)
    hue, sat, val = _hsv(rgb)
    hue, sat, val = hue.reshape(k, -1) / 30.0, sat.reshape(k, -1), val.reshape(k, -1)  # hue in 12 bins
    # Soft binning (each pixel split between neighbouring bins) keeps the histogram continuous in
    # time, so a crossfade between flat colours does not jump from one bin to the next.
    u = hue - 0.5
    lo = np.floor(u).astype(np.int64)
    frac = (u - lo).astype(np.float32)
    lo %= 12
    hi = (lo + 1) % 12
    chroma = np.clip((sat - 0.10) / 0.10, 0, 1) * np.clip((val - 0.10) / 0.10, 0, 1)
    strong = np.clip((sat - 0.30) / 0.40, 0, 1)
    grey = np.clip((y.reshape(k, -1) - y.reshape(k, -1).mean(axis=1, keepdims=True)) * 4 + 1, 0, 2)
    g0 = np.minimum(np.floor(grey).astype(np.int64), 1)
    gf = grey - g0
    nb = 27
    offset = np.arange(k)[:, None] * nb
    hist = np.zeros(k * nb, np.float64)
    for bins, weights in ((2 * lo, chroma * (1 - frac) * (1 - strong)), (2 * lo + 1, chroma * (1 - frac) * strong),
                          (2 * hi, chroma * frac * (1 - strong)), (2 * hi + 1, chroma * frac * strong),
                          (24 + g0, (1 - chroma) * (1 - gf)), (25 + g0, (1 - chroma) * gf)):
        hist += np.bincount((offset + bins).ravel(), weights=weights.ravel(), minlength=k * nb)
    hist = (hist.reshape(k, nb) / (h * w)).astype(np.float32)
    bright = np.percentile(y.reshape(k, -1), 99.5, axis=1).astype(np.float32)
    return layout.astype(np.float32), hist, bright


def _scene_features(path: str, timeout: float = 600) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Decode ``path`` at ``SCENE_FPS`` / ``SCENE_SIZE`` in one ffmpeg call and reduce the frames
    chunk by chunk (memory stays flat for long videos)."""
    w, h = SCENE_SIZE
    size = w * h * 3
    cmd = [_ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-an", "-sn", "-vf",
           f"fps={SCENE_FPS:g},scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err)
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            while True:
                buf = proc.stdout.read(size * 256)
                k = len(buf) // size
                if k == 0:
                    break
                parts.append(_frame_features(np.frombuffer(buf[: k * size], np.uint8).reshape(k, h, w, 3)))
            proc.stdout.close()
            code = proc.wait()
        finally:
            timer.cancel()
        err.seek(0)
        msg = err.read().decode(errors="replace").strip()
    if code != 0 or not parts:
        raise RuntimeError(f"ffmpeg frame decoding failed: {msg[-300:]}")
    return tuple(np.concatenate(p) for p in zip(*parts))  # type: ignore[return-value]


def _no_flash(dist: Callable, i: int, n: int, jump: float, inner: int, reach: int, rho: float) -> bool:
    """False if the content on both sides of boundary ``i`` matches again within ``reach`` frames
    beyond the ``inner`` transition frames (a flash, an occlusion, a brief insert)."""
    a = np.arange(inner + 1, inner + reach + 1)
    b = np.arange(inner, inner + reach)
    A, B = (m.ravel() for m in np.meshgrid(a, b))
    ok = (A + B > 2 * inner + 1) & (i - A >= 0) & (i + B < n)
    return not ok.any() or float(np.min(dist(i - A[ok], i + B[ok]))) >= rho * jump


def shot_boundaries(layout: np.ndarray, hist: np.ndarray, bright: np.ndarray, fps: float = SCENE_FPS,
                    cut_min: float = CUT_MIN, min_shot_s: float = MIN_SHOT_S) -> list[tuple[float, str]]:
    """``[(time_s, kind)]`` shot boundaries (``kind`` = ``"cut"`` or ``"gradual"``) from per-frame
    features sampled at ``fps`` (see ``_frame_features``). Pure numpy; ``detect_cuts`` wraps it."""
    n = len(layout)
    if n < 2:
        return []

    def dist(i, j):
        return 4.0 * np.abs(layout[i] - layout[j]).mean(-1) + 0.5 * np.abs(hist[i] - hist[j]).sum(-1)

    # 1. hard cuts: a one-frame spike well above the local level of change, that does not revert
    d1 = np.r_[0.0, dist(np.arange(n - 1), np.arange(1, n))]
    span, reach = int(round(fps)), max(1, int(round(FLASH_S * fps)))
    k = max(1, int(round(CUT_SPAN_S * fps)))
    cuts: list[tuple[float, float]] = []
    for i in np.nonzero(d1 >= cut_min)[0]:
        jump = float(d1[i])
        local = np.r_[d1[max(1, i - span):max(1, i - 1)], d1[i + 2:i + span + 1]]
        level = max(float(np.median(local)) if len(local) else 0.0, 0.025)
        side = max([float(d1[j]) for j in (i - 2, i - 1, i + 1, i + 2) if 1 <= j < n] or [0.0])
        total = float(dist(max(0, i - 1 - k), min(n - 1, i + k)))  # change across +-CUT_SPAN_S
        if (jump >= CUT_RATIO * level and jump >= CUT_PEAK * side and jump >= CUT_SHARE * total
                and _no_flash(dist, i, n, jump, 0, reach, FLASH_RHO)):
            cuts.append((i / fps, jump / level))

    # 2. gradual transitions at fps / GRADUAL_STEP: the change across a window of 2h stands out
    #    against the change over the same gap inside the shots on either side
    sel = np.arange(0, n, GRADUAL_STEP)
    m, gfps = len(sel), fps / GRADUAL_STEP
    gradual: list[tuple[float, float, float]] = []
    for half_s in GRADUAL_HALF_S:
        h = max(1, int(round(half_s * gfps)))
        if m < 2 * h + 3:
            continue
        ii = np.arange(h + 1, m - h - 1)
        across = np.full(m, np.nan)  # must hold for two neighbouring pairs: robust to a single odd frame
        across[ii] = np.minimum(dist(sel[ii - h], sel[ii + h]), dist(sel[ii - h - 1], sel[ii + h + 1]))
        within = np.zeros(m)
        for lo, hi in ((ii - 3 * h, ii - h), (ii + h, ii + 3 * h)):
            ok = (lo >= 0) & (hi < m)
            within[ii[ok]] = np.maximum(within[ii[ok]], dist(sel[lo[ok]], sel[hi[ok]]))
        score = across - within
        for i in ii[(across[ii] >= GRADUAL_MIN) & (across[ii] >= GRADUAL_RATIO * np.maximum(within[ii], 0.05))]:
            s = score[i]
            peak = s >= np.nanmax(score[max(h + 1, i - h):min(m - h - 1, i + h + 1)])
            first = i - 1 < h + 1 or score[i - 1] < s - 1e-6
            if not (peak and first):
                continue  # only the first sample of a peak (plateau)
            j = i
            while j + 1 < m - h - 1 and score[j + 1] >= s - 1e-6:
                j += 1
            c = (i + j) // 2  # centre of a plateau
            if _no_flash(lambda a, b: dist(sel[a], sel[b]), c, m, float(across[i]), h,
                         max(1, int(round(GRADUAL_RETURN_S * gfps))), GRADUAL_RHO):
                gradual.append((c / gfps, float(across[i] / max(within[i], 0.05)), h / gfps))

    # 3. merge: hard cuts (strongest first) win over gradual transitions whose window they explain;
    #    among gradual candidates the smallest window wins (it locates the transition best)
    kept: list[tuple[float, str]] = []
    for t, _ in sorted(cuts, key=lambda c: -c[1]):
        if all(abs(t - u) >= min_shot_s for u, _ in kept):
            kept.append((t, "cut"))
    for t, _, half in sorted(gradual, key=lambda g: (g[2], -g[1])):
        if all(abs(t - u) >= min_shot_s and abs(t - u) > half + 1e-9 for u, _ in kept):
            kept.append((t, "gradual"))
    kept.sort()

    # 4. black frames: fade-out + black + fade-in is one boundary (at the end of the black run);
    #    black leaders and tails are not shots
    black = bright[sel] < BLACK_V
    i = 0
    while i < m:
        if not black[i]:
            i += 1
            continue
        a = i
        while i < m and black[i]:
            i += 1
        ta, tb = a / gfps, i / gfps
        inside = [bd for bd in kept if ta - FADE_S <= bd[0] <= tb + FADE_S]
        kept = [bd for bd in kept if bd not in inside]
        if a > 0 and i < m and inside:
            kept.append((tb, "gradual" if all(kind == "gradual" for _, kind in inside) else "cut"))
        kept.sort()

    # 5. first / last segments shorter than EDGE_S are leaders or fade tails; enforce min shot length
    duration = n / fps
    out: list[tuple[float, str]] = []
    for t, kind in kept:
        if EDGE_S <= t <= duration - EDGE_S and (not out or t - out[-1][0] >= min_shot_s - 1e-9):
            out.append((round(float(t), 3), kind))
    return out


def detect_cuts(path: str, threshold: float = CUT_MIN, min_shot_s: float = MIN_SHOT_S,
                transitions: Optional[list] = None) -> list[float]:
    """Timestamps (s) of the shot boundaries of a video: hard cuts and gradual transitions
    (dissolves, fades, wipes, animated graphic / title changes), sorted. ``threshold`` is the hard
    cut distance ``CUT_MIN``. Pass a list as ``transitions`` to also get ``{"t", "kind"}`` per
    boundary, ``kind`` = ``"cut"`` or ``"gradual"``."""
    bounds = shot_boundaries(*_scene_features(path), cut_min=threshold, min_shot_s=min_shot_s)
    if transitions is not None:
        transitions.extend({"t": t, "kind": kind} for t, kind in bounds)
    return [t for t, _ in bounds]


def _scene_cut_velocity(path: str, info: dict) -> tuple[dict, dict]:
    duration = info.get("duration_s")
    if not duration:
        raise RuntimeError("video duration unknown")
    transitions: list[dict] = []
    cuts = detect_cuts(path, transitions=transitions)
    n_hard = sum(tr["kind"] == "cut" for tr in transitions)
    shots = len(cuts) + 1
    value = duration / shots
    shown = ", ".join(f"{tr['t']:g}{'' if tr['kind'] == 'cut' else 'g'}" for tr in transitions[:25]) + (
        ", ..." if len(transitions) > 25 else "")
    evidence = (f"frame differences at {SCENE_FPS:g} fps ({SCENE_SIZE[0]}x{SCENE_SIZE[1]} luma layout + colour "
                f"histogram), min shot {MIN_SHOT_S:g} s, black leaders / fades merged: {len(cuts)} cuts "
                f"({n_hard} hard, {len(cuts) - n_hard} gradual = dissolve / fade / wipe / animated)"
                f"{' at ' + shown + ' s (g = gradual)' if cuts else ''} -> {shots} shots over {duration:.2f} s "
                f"= {value:.2f} s/shot")
    model = f"numpy {np.__version__} shot detector on ffmpeg {_ffmpeg_version()} frames ({METHOD_VERSION})"
    return (_values("scene_cut_velocity", round(value, 3), evidence, model),
            {"cuts": cuts, "transitions": transitions, "shots": shots, "duration_s": duration})


# =============================================================================================
# Dominant colour tone
# =============================================================================================
def _hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """uint8 RGB (..., 3) -> hue in degrees [0, 360), saturation and value in [0, 1] (flattened)."""
    x = rgb.reshape(-1, 3).astype(np.float32) / 255.0
    r, g, b = x[:, 0], x[:, 1], x[:, 2]
    mx, mn = x.max(axis=1), x.min(axis=1)
    d = mx - mn
    s = np.where(mx > 0, d / np.maximum(mx, 1e-6), 0.0)
    h = np.zeros_like(mx)
    nz = d > 1e-6
    rm = nz & (mx == r)
    gm = nz & (mx == g) & ~rm
    bm = nz & ~rm & ~gm
    h[rm] = ((g - b)[rm] / d[rm]) % 6
    h[gm] = (b - r)[gm] / d[gm] + 2
    h[bm] = (r - g)[bm] / d[bm] + 4
    return (h * 60.0) % 360.0, s, mx


def color_tone(rgb: np.ndarray) -> tuple[str, dict]:
    """Map RGB pixels (uint8, any shape ending in 3) onto a ``dominant_color_tone`` label.

    Every pixel goes into exactly one class:

    * dark     V < 0.25
    * neutral  S < 0.15 (white, grey), or beige: hue 20-55 deg, S < 0.35, V >= 0.60
    * pastel   V >= 0.75 and S < 0.45 (light, soft colour)
    * warm     any other coloured pixel with hue < 65 or >= 330 deg (red, orange, yellow, pink)
    * cool     any other coloured pixel (green, cyan, blue, purple)

    Rules, first match wins:

    1. dark share >= 0.50 or mean V < 0.30                          -> dark_moody
    2. coloured (warm + cool) share >= 0.30, or larger than both neutral and pastel:
       * >= 3 of the six 60-degree hue sectors (red, yellow, green, cyan, blue, magenta) each hold
         >= 10% of the saturated (S >= 0.40) coloured pixels, no sector holds > 50%, and neither
         warm nor cool has > 70% of the coloured pixels            -> vibrant_multicolor
       * else the larger of warm / cool                            -> warm or cool
    3. pastel share >= neutral share                               -> pastel
    4. otherwise                                                   -> neutral

    Black-and-white footage has S ~ 0, so it is neutral, or dark_moody when mostly dark.
    """
    h, s, v = _hsv(rgb)
    n = len(v)
    if n == 0:
        raise ValueError("no pixels")
    dark = v < DARK_V
    beige = (h >= BEIGE_HUE[0]) & (h < BEIGE_HUE[1]) & (s < BEIGE_S) & (v >= BEIGE_V)
    neutral = ~dark & ((s < NEUTRAL_S) | beige)
    pastel = ~dark & ~neutral & (v >= PASTEL_V) & (s < PASTEL_S)
    colored = ~dark & ~neutral & ~pastel
    warm_hue = (h < WARM_HUES[0]) | (h >= WARM_HUES[1])
    warm = colored & warm_hue
    cool = colored & ~warm_hue
    shares = {k: float(m.sum()) / n for k, m in
              (("dark", dark), ("neutral", neutral), ("pastel", pastel), ("warm", warm), ("cool", cool))}
    mean_v = float(v.mean())
    col = shares["warm"] + shares["cool"]

    sat = colored & (s >= SATURATED_S)
    sectors = np.bincount((((h[sat] + 30.0) % 360.0) // 60.0).astype(int), minlength=6)[:6]
    sector_share = sectors / max(int(sat.sum()), 1)
    n_hues = int((sector_share >= 0.10).sum())

    if shares["dark"] >= 0.5 or mean_v < 0.30:
        label, reason = "dark_moody", "mostly dark"
    elif col >= 0.30 or col > max(shares["neutral"], shares["pastel"]):
        family = max(shares["warm"], shares["cool"]) / col
        if n_hues >= 3 and sector_share.max() <= 0.50 and family <= 0.70:
            label, reason = "vibrant_multicolor", f"{n_hues} saturated hue sectors, none dominant"
        else:
            label = "warm" if shares["warm"] >= shares["cool"] else "cool"
            reason = f"coloured pixels {family:.0%} {label}"
    elif shares["pastel"] >= shares["neutral"]:
        label, reason = "pastel", "light low-saturation colour dominates"
    else:
        label, reason = "neutral", "white / grey / beige dominates"
    stats = {**{k: round(x, 3) for k, x in shares.items()}, "mean_value": round(mean_v, 3),
             "saturated_hue_sectors": n_hues, "reason": reason}
    return label, stats


def _image_pixels(path: str) -> np.ndarray:
    from PIL import Image

    with Image.open(path) as im:
        im.seek(0)
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))  # transparency counts as white canvas
        im = Image.alpha_composite(bg, im).convert("RGB")
        im = im.resize((COLOR_SIDE, COLOR_SIDE), Image.BOX)
        return np.asarray(im, dtype=np.uint8)


def _video_frames(path: str, duration: Optional[float], n: int = COLOR_FRAMES) -> np.ndarray:
    """``n`` RGB frames (n, SIDE, SIDE, 3) at evenly spaced segment midpoints, one ffmpeg call."""
    if duration and duration > 0:
        rate, start = n / duration, duration / (2 * n)
    else:
        rate, start = 1.0, 0.0
    cmd = [_ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", path,
           "-an", "-sn", "-vf", f"fps={rate:.6f},scale={COLOR_SIDE}:{COLOR_SIDE}:flags=area",
           "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    out = _run(cmd)
    size = COLOR_SIDE * COLOR_SIDE * 3
    k = len(out.stdout) // size
    if out.returncode != 0 or k == 0:
        raise RuntimeError(f"ffmpeg frame sampling failed: {out.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(out.stdout[: k * size], dtype=np.uint8).reshape(k, COLOR_SIDE, COLOR_SIDE, 3)


def _dominant_color_tone(path: str, media_type: str, info: dict) -> tuple[dict, dict]:
    if media_type == "image":
        pixels = _image_pixels(path)
        where = f"image resized to {COLOR_SIDE}x{COLOR_SIDE}"
        model = f"hsv-rules (pillow + numpy {np.__version__}) ({METHOD_VERSION})"
    else:
        pixels = _video_frames(path, info.get("duration_s"))
        where = f"{len(pixels)} frames at {COLOR_SIDE}x{COLOR_SIDE}"
        model = f"hsv-rules (ffmpeg {_ffmpeg_version()} + numpy {np.__version__}) ({METHOD_VERSION})"
    label, stats = color_tone(pixels)
    evidence = (f"HSV pixel shares over {where}: dark {stats['dark']:.0%}, neutral {stats['neutral']:.0%}, "
                f"pastel {stats['pastel']:.0%}, warm {stats['warm']:.0%}, cool {stats['cool']:.0%}; "
                f"mean brightness {stats['mean_value']:.2f} -> {label} ({stats['reason']})")
    return _values("dominant_color_tone", None, evidence, model, raw=label), {"color": stats}


# =============================================================================================
# Audio: decode, acoustic energy and tempo
# =============================================================================================
def load_audio(path: str, sr: int = AUDIO_SR, max_s: float = MAX_AUDIO_S) -> np.ndarray:
    """First audio stream as mono float32 PCM at ``sr`` Hz (empty array if the file has none)."""
    cmd = [_ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0?", "-vn",
           "-ac", "1", "-ar", str(sr), "-t", f"{max_s:g}", "-f", "f32le", "pipe:1"]
    out = _run(cmd)
    if out.returncode != 0:
        err = out.stderr.decode(errors="replace")
        if "does not contain any stream" in err:
            return np.zeros(0, dtype=np.float32)
        raise RuntimeError(f"ffmpeg audio decode failed: {err[-300:]}")
    return np.frombuffer(out.stdout, dtype=np.float32).copy()


def _dbfs(x: float) -> float:
    return float(20 * np.log10(x)) if x > 0 else float("-inf")


def loudness(y: np.ndarray) -> dict:
    """RMS and peak level in dBFS, and the 0-1 energy mapped from RMS via ``ENERGY_DB_RANGE``."""
    if len(y) == 0:
        return {"rms_dbfs": float("-inf"), "peak_dbfs": float("-inf"), "energy": 0.0, "silent": True}
    rms_db = _dbfs(float(np.sqrt(np.mean(np.square(y, dtype=np.float64)))))
    peak_db = _dbfs(float(np.max(np.abs(y))))
    lo, hi = ENERGY_DB_RANGE
    energy = 0.0 if not np.isfinite(rms_db) else float(np.clip((rms_db - lo) / (hi - lo), 0.0, 1.0))
    return {"rms_dbfs": rms_db, "peak_dbfs": peak_db, "energy": energy, "silent": peak_db < SILENT_DBFS}


def onset_envelopes(y: np.ndarray, sr: int = AUDIO_SR, hop: int = TEMPO_HOP,
                    n_fft: int = 1024) -> dict[str, np.ndarray]:
    """Spectral-flux onset strength (numpy only), one value per ``hop`` samples: the full spectrum
    plus the ``ONSET_BANDS``. A music bed under a voiceover often only shows its beat in the low band
    (kick, bass) or the high band (hi-hats), where speech has less energy."""
    if len(y) < n_fft + hop:
        return {}
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop]
    mag = np.abs(np.fft.rfft(frames * np.hanning(n_fft).astype(np.float32), axis=1))
    rise = np.maximum(0.0, np.diff(np.log1p(100.0 * mag), axis=0))
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    k = max(1, int(round(0.25 * sr / hop)))  # remove the slowly varying level: ~0.5 s local mean
    out = {}
    for band, (lo, hi) in {"full": (0.0, sr), **ONSET_BANDS}.items():
        flux = rise[:, (freqs >= lo) & (freqs < hi)].mean(axis=1)
        local = np.convolve(flux, np.ones(2 * k + 1) / (2 * k + 1), mode="same")
        out[band] = np.maximum(0.0, flux - local).astype(np.float32)
    return out


def pulse(y: np.ndarray, sr: int = AUDIO_SR) -> tuple[Optional[float], float, Optional[str]]:
    """``(bpm, pulse_clarity, band)`` from the clearest onset band (numpy only).

    Bands whose mean onset strength is below ``ONSET_FLOOR`` (steady tones, drones) are ignored:
    normalised autocorrelation would otherwise turn tiny numeric ripples into a "beat"."""
    best: tuple[Optional[float], float, Optional[str]] = (None, 0.0, None)
    for band, env in onset_envelopes(y, sr).items():
        if env.mean() < ONSET_FLOOR:
            continue
        bpm, clarity = tempo_autocorr(env, sr / TEMPO_HOP)
        if bpm is not None and clarity > best[1]:
            best = (bpm, clarity, band)
    return best


def tempo_autocorr(env: np.ndarray, fps: float, bpm_range: tuple[float, float] = TEMPO_RANGE) -> tuple[Optional[float], float]:
    """Tempo (BPM) and pulse clarity (0-1) from the onset envelope's autocorrelation.

    Clarity is the normalised (unbiased) autocorrelation at the chosen beat period. Among the peaks
    in ``bpm_range`` the one with the highest autocorrelation x log-normal tempo prior (centred on
    120 BPM, one octave wide) wins, which resolves most half / double tempo ambiguity.
    """
    n = len(env)
    lo_lag = int(np.floor(fps * 60.0 / bpm_range[1]))
    hi_lag = int(np.ceil(fps * 60.0 / bpm_range[0]))
    if n < 2 * hi_lag or not np.any(env > 0):
        return None, 0.0
    x = env - env.mean()
    ac = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * n)) ** 2)[:n]
    if ac[0] <= 0:
        return None, 0.0
    ac = ac / ac[0] * n / (n - np.arange(n))  # normalised, unbiased
    lags = np.arange(max(lo_lag, 1), min(hi_lag, n - 2) + 1)
    peaks = [L for L in lags if ac[L] >= ac[L - 1] and ac[L] >= ac[L + 1] and ac[L] > 0]
    if not peaks:
        return None, 0.0
    prior = lambda L: np.exp(-0.5 * np.log2((60.0 * fps / L) / 120.0) ** 2)  # noqa: E731
    best = max(peaks, key=lambda L: ac[L] * prior(L))
    a, b, c = ac[best - 1], ac[best], ac[best + 1]
    denom = a - 2 * b + c
    shift = 0.5 * (a - c) / denom if denom < 0 else 0.0  # parabolic peak refinement
    lag = best + float(np.clip(shift, -0.5, 0.5))
    return 60.0 * fps / lag, float(np.clip(b, 0.0, 1.0))


def _librosa():
    try:
        import librosa

        return librosa
    except Exception:  # ImportError, or numba / soundfile problems at import
        return None


def _tempo_librosa(librosa: Any, y: np.ndarray, sr: int) -> Optional[float]:
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=TEMPO_HOP)
    tempo, beats = librosa.beat.beat_track(onset_envelope=env, sr=sr, hop_length=TEMPO_HOP, units="time")
    bpm = float(np.atleast_1d(tempo)[0]) if np.size(tempo) else 0.0
    beats = np.asarray(beats, dtype=float)
    if len(beats) >= 4:  # refine the frame-quantised tempo with the tracked beat intervals
        ibi = np.diff(beats)
        med = np.median(ibi)
        steady = ibi[np.abs(ibi - med) <= 0.25 * med]
        if len(steady) >= 3:
            bpm = 60.0 / float(steady.mean())
    return bpm if bpm > 0 else None


def acoustic_profile(y: np.ndarray, sr: int = AUDIO_SR) -> dict:
    """Loudness, energy, pulse clarity and tempo of a mono signal. ``bpm`` is None without a pulse."""
    prof = loudness(y)
    prof.update(bpm=None, pulse_clarity=0.0, pulse_band=None, numpy_bpm=None, tempo_method=None)
    if prof["silent"] or len(y) < 2 * sr:
        return prof
    bpm, clarity, band = pulse(y, sr)
    prof.update(pulse_clarity=round(clarity, 3), pulse_band=band,
                numpy_bpm=None if bpm is None else round(bpm, 1))
    if bpm is None or clarity < PULSE_CLARITY_MIN:
        return prof
    method = "numpy onset autocorrelation"
    librosa = _librosa()
    if librosa is not None:
        lb = _tempo_librosa(librosa, y, sr)
        if lb is not None:
            bpm, method = lb, "librosa beat_track"
    prof.update(bpm=round(float(bpm), 1), tempo_method=method)
    return prof


def tempo_confidence(clarity: float) -> float:
    """Row confidence for ``acoustic_energy`` from the pulse clarity (see ``TEMPO_CONFIDENCE``)."""
    return next(conf for floor, conf in TEMPO_CONFIDENCE if clarity >= floor)


def _acoustic_energy(audio: Optional[np.ndarray]) -> tuple[dict, dict]:
    librosa = _librosa()
    model = (f"ffmpeg {_ffmpeg_version()} + numpy {np.__version__} RMS/onset autocorrelation"
             f"{f' + librosa {librosa.__version__} beat_track' if librosa else ''} ({METHOD_VERSION})")
    confidence = 1.0
    if audio is None:
        prof = {**loudness(np.zeros(0, np.float32)), "bpm": None}
        evidence = "no audio stream -> silent: energy 0, bpm null"
    else:
        prof = acoustic_profile(audio)
        lo, hi = ENERGY_DB_RANGE
        if prof["silent"]:
            evidence = f"silent track (peak {prof['peak_dbfs']:.1f} dBFS < {SILENT_DBFS:g}) -> energy 0, bpm null"
        else:
            clarity = f"pulse clarity {prof['pulse_clarity']:.2f}" + (
                f" ({prof['pulse_band']} band)" if prof["pulse_band"] else " (no periodic onsets)")
            tempo = (f"{prof['bpm']:g} BPM by {prof['tempo_method']}, {clarity} >= {PULSE_CLARITY_MIN:g}"
                     if prof["bpm"] is not None else
                     f"no clear beat: {clarity} < {PULSE_CLARITY_MIN:g} -> bpm null")
            confidence = tempo_confidence(prof["pulse_clarity"])
            weak = " (weak pulse)" if confidence < 1.0 else ""
            evidence = (f"RMS {prof['rms_dbfs']:.1f} dBFS (peak {prof['peak_dbfs']:.1f}) over "
                        f"{len(audio) / AUDIO_SR:.1f} s; energy = (RMS + {-lo:g}) / {hi - lo:g} dB, clipped "
                        f"= {prof['energy']:.2f}; tempo: {tempo}; confidence {confidence:g}{weak}. "
                        f"Note: energy is RMS loudness (signal level), not perceived intensity: a loud "
                        f"voiceover scores like loud music and mastering level matters. bpm is "
                        f"low-confidence when speech and music are mixed (the beat of a music bed under "
                        f"a voiceover is partly masked; half / double tempo errors are possible).")
    energy = round(prof["energy"], 3)
    raw = json.dumps({"energy": energy, "bpm": prof["bpm"]})
    values = _values("acoustic_energy", energy, evidence, model, raw=raw)
    values["confidence"] = confidence
    return values, {"audio": _jsonable(prof)}


# =============================================================================================
# Speech rate
# =============================================================================================
_WHISPER: dict[str, Any] = {}
_WHISPER_LOCK = threading.Lock()
_WARNED: set[str] = set()


def speech_available() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except Exception:
        return False


def _whisper(model_size: str) -> Any:
    """One shared CPU int8 WhisperModel per size (thread-safe; CTranslate2 queues concurrent calls)."""
    from faster_whisper import WhisperModel

    with _WHISPER_LOCK:
        if model_size not in _WHISPER:
            _WHISPER[model_size] = WhisperModel(model_size, device="cpu", compute_type="int8")
        return _WHISPER[model_size]


def _whisper_version() -> str:
    try:
        import faster_whisper

        return getattr(faster_whisper, "__version__", "?")
    except Exception:
        return "?"


def _count_words(text: str) -> int:
    return len(re.findall(r"[^\W_]+(?:['’][^\W_]+)*", text))


def transcribe(source: Union[str, np.ndarray], model_size: str = WHISPER_MODEL,
               language: Optional[str] = None) -> dict:
    """Speech-to-text with faster-whisper (CPU, int8, Silero VAD on).

    ``source`` is a media path or 16 kHz mono float32 PCM. Returns ``{text, language,
    language_probability, segments: [{start, end, text, words}], word_count, speech_s, model}``.
    Segments whisper itself flags as non-speech (no_speech_prob > 0.6 and avg_logprob < -1) are
    dropped. Segment bounds are tightened to their first and last word (word timestamps);
    ``speech_s`` is computed by :func:`speech_time`.
    """
    audio = load_audio(source) if isinstance(source, str) else np.asarray(source, dtype=np.float32)
    model = _whisper(model_size)
    result = {"text": "", "language": None, "language_probability": None, "segments": [],
              "word_count": 0, "speech_s": 0.0,
              "model": f"faster-whisper {_whisper_version()} {model_size} int8"}
    if len(audio) == 0:
        return result
    segments, info = model.transcribe(audio, language=language, vad_filter=True, word_timestamps=True,
                                      beam_size=5, condition_on_previous_text=False)
    kept = []
    for seg in segments:
        if getattr(seg, "no_speech_prob", 0.0) > 0.6 and getattr(seg, "avg_logprob", 0.0) < -1.0:
            continue
        text = (seg.text or "").strip()
        words = [w for w in (getattr(seg, "words", None) or []) if _count_words(w.word)]
        start, end = (words[0].start, words[-1].end) if words else (seg.start, seg.end)
        n = _count_words(text)
        if n == 0 or end <= start:
            continue
        kept.append({"start": round(float(start), 2), "end": round(float(end), 2), "text": text, "words": n})
    result.update(
        text=" ".join(s["text"] for s in kept),
        language=getattr(info, "language", None),
        language_probability=getattr(info, "language_probability", None),
        segments=kept,
        word_count=sum(s["words"] for s in kept),
        speech_s=round(speech_time(kept), 2),
    )
    return result


def speech_time(segments: list[dict], max_pause_s: float = MAX_PAUSE_S) -> float:
    """Seconds of speech: segment durations plus the pauses between consecutive segments that are
    shorter than ``max_pause_s`` (natural phrase and sentence breaks belong to the speaking rate;
    longer gaps, e.g. a music break between two voiceover lines, do not)."""
    total, prev_end = 0.0, None
    for s in sorted(segments, key=lambda s: s["start"]):
        total += s["end"] - s["start"]
        if prev_end is not None and 0 < s["start"] - prev_end < max_pause_s:
            total += s["start"] - prev_end
        prev_end = s["end"] if prev_end is None else max(prev_end, s["end"])
    return total


def _speech_rate(audio: Optional[np.ndarray], whisper_model: str) -> tuple[Optional[dict], dict]:
    ff = f"ffmpeg {_ffmpeg_version()} ({METHOD_VERSION})"
    if audio is None:
        return _not_applicable("no audio stream -> no speech", ff), {}
    level = loudness(audio)
    if level["silent"]:
        return _not_applicable(f"silent track (peak {level['peak_dbfs']:.1f} dBFS) -> no speech", ff), {}
    if not speech_available():
        if "whisper" not in _WARNED:
            _WARNED.add("whisper")
            log.warning("faster-whisper is not installed: speech_rate is not measured "
                        "(pip install faster-whisper)")
        return None, {}
    t = transcribe(audio, model_size=whisper_model)
    model = f"{t['model']} ({METHOD_VERSION})"
    excerpt = t["text"][:120] + ("..." if len(t["text"]) > 120 else "")
    if t["word_count"] < MIN_WORDS or t["speech_s"] <= 0:
        return (_not_applicable(f"faster-whisper found no speech ({t['word_count']} words) "
                                f"{('- ' + repr(excerpt)) if excerpt else ''}".strip(), model),
                {"transcript": t})
    wpm = t["word_count"] / (t["speech_s"] / 60.0)
    evidence = (f"faster-whisper ({t['language']}): {t['word_count']} words in {len(t['segments'])} "
                f"segments, {t['speech_s']:.1f} s of speech (pauses < {MAX_PAUSE_S:g} s included) "
                f"-> {wpm:.0f} WPM; transcript: {excerpt!r}")
    return _values("speech_rate", round(wpm, 1), evidence, model), {"transcript": t}


# =============================================================================================
# Rows, per creative and batch
# =============================================================================================
def _values(feature: str, num: Optional[float], evidence: str, model: str, raw: Optional[str] = None) -> dict:
    f = tx.FEATURES_BY_NAME[feature]
    return {"feature_name": feature, "applicability": tx.APPLICABLE,
            "raw_value": raw if raw is not None else _fmt(num), "numeric_value": num,
            "normalized_score": tx.normalize(f, num), "evidence": evidence, "model": model}


def _not_applicable(evidence: str, model: str) -> dict:
    return {"feature_name": "speech_rate", "applicability": tx.NOT_APPLICABLE, "raw_value": None,
            "numeric_value": None, "normalized_score": None, "evidence": evidence, "model": model}


def _row(creative_id: str, media_type: str, values: dict, extracted_at: datetime) -> dict:
    f = tx.FEATURES_BY_NAME[values["feature_name"]]
    row = dict.fromkeys(tx.FINGERPRINT_COLUMNS)
    row.update(creative_id=creative_id, media_type=media_type, feature_category=f.category,
               unit=f.unit.get(media_type), is_approximate=False, confidence=1.0, source="measured",
               prompt_version=None, extracted_at=extracted_at)
    row.update(values)  # a feature may override confidence (acoustic_energy: pulse clarity)
    return row


def _fmt(x: Optional[float]) -> Optional[str]:
    if x is None:
        return None
    return str(int(x)) if float(x).is_integer() else str(round(x, 4))


def _jsonable(d: dict) -> dict:
    return {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in d.items()}


def measure_creative(path: str, creative_id: str, media_type: str,
                     tools: Iterable[str] = MEASURABLE_FEATURES, *, whisper_model: str = WHISPER_MODEL,
                     extracted_at: Optional[datetime] = None, details: Optional[dict] = None,
                     errors: Optional[list] = None) -> list[dict]:
    """Measured reference rows for one creative (only features that apply to ``media_type``).

    ``tools`` selects features from ``MEASURABLE_FEATURES``. ``details``, if given, is filled with
    by-products: ``probe``, ``cuts`` (with ``transitions``: ``{t, kind}``), ``color``, ``audio`` and
    ``transcript``. A failing tool raises,
    unless ``errors`` is a list: then ``{creative_id, tool, error}`` is appended and the other tools
    still run.
    """
    if media_type not in ("image", "video"):
        raise ValueError(f"media_type must be 'image' or 'video', got {media_type!r}")
    tools = list(tools)
    bad = set(tools) - set(MEASURABLE_FEATURES)
    if bad:
        raise ValueError(f"cannot measure {sorted(bad)}; measurable: {MEASURABLE_FEATURES}")
    extracted_at = extracted_at or datetime.now(timezone.utc)
    details = details if details is not None else {}
    wanted = [t for t in MEASURABLE_FEATURES if t in tools and tx.FEATURES_BY_NAME[t].applies_to(media_type)]
    rows: list[dict] = []

    def attempt(tool: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception as exc:
            if errors is None:
                raise
            log.warning("%s: %s failed: %s", creative_id, tool, exc)
            errors.append({"creative_id": creative_id, "tool": tool, "error": f"{type(exc).__name__}: {exc}"})
            return None

    info = attempt("probe", lambda: probe(path))
    if info is None:
        return rows
    details["probe"] = info
    audio_cache: dict = {}

    def audio() -> Optional[np.ndarray]:
        if "y" not in audio_cache:
            audio_cache["y"] = load_audio(path) if info["has_audio"] else None
        return audio_cache["y"]

    jobs = {
        "scene_cut_velocity": lambda: _scene_cut_velocity(path, info),
        "dominant_color_tone": lambda: _dominant_color_tone(path, media_type, info),
        "acoustic_energy": lambda: _acoustic_energy(audio()),
        "speech_rate": lambda: _speech_rate(audio(), whisper_model),
    }
    for tool in wanted:
        out = attempt(tool, jobs[tool])
        if out is None:
            continue
        values, extra = out
        details.update(extra)
        if values is not None:
            rows.append(_row(creative_id, media_type, values, extracted_at))
    return rows


def measure_batch(creatives: Iterable[dict], path_of: Callable[[dict], str], max_workers: int = 4,
                  *, tools: Iterable[str] = MEASURABLE_FEATURES, whisper_model: str = WHISPER_MODEL,
                  extracted_at: Optional[datetime] = None,
                  details: Optional[dict] = None) -> tuple[list[dict], list[dict]]:
    """Measure many creatives concurrently. ``creatives`` are manifest records with ``creative_id``
    and ``media_type``; ``path_of(record)`` gives a local / Volume path.

    Returns ``(rows, errors)`` in input order; ``errors`` holds ``{creative_id, tool, error}`` for
    every failed tool (the creative's other features are still measured). Pass a dict as
    ``details`` to collect per-creative by-products, e.g. ``details[cid]["transcript"]``.
    """
    creatives = list(creatives)
    extracted_at = extracted_at or datetime.now(timezone.utc)
    tools = tuple(tools)
    if "speech_rate" in tools and speech_available():  # load the model once, before the threads
        try:
            _whisper(whisper_model)
        except Exception as exc:
            log.warning("could not load faster-whisper %r: %s", whisper_model, exc)

    def work(c: dict) -> tuple[list[dict], list[dict], dict]:
        errs: list[dict] = []
        det: dict = {}
        try:
            rows = measure_creative(path_of(c), c["creative_id"], c["media_type"], tools,
                                    whisper_model=whisper_model, extracted_at=extracted_at,
                                    details=det, errors=errs)
        except Exception as exc:  # bad record / path_of failure
            rows, errs = [], errs + [{"creative_id": c.get("creative_id"), "tool": "measure",
                                      "error": f"{type(exc).__name__}: {exc}"}]
        return rows, errs, det

    rows: list[dict] = []
    errors: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        for c, (r, e, d) in zip(creatives, pool.map(work, creatives)):
            rows.extend(r)
            errors.extend(e)
            if details is not None:
                details[c.get("creative_id")] = d
    return rows, errors
