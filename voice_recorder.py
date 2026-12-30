# -*- coding: utf-8 -*-
"""Microphone capture + audio helpers for TM Voice to Text.

Uses sounddevice (PortAudio) for the real microphone and numpy for resampling
to the 16 kHz mono float32 PCM that the Shenava engine expects.
"""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import sounddevice as sd

TARGET_SR = 16000


def read_f32(path: str | Path) -> np.ndarray:
    """Read a raw little-endian float32 mono PCM file (16 kHz expected)."""
    data = np.fromfile(str(path), dtype="<f4")
    return np.ascontiguousarray(data, dtype=np.float32)


def write_f32(path: str | Path, pcm: np.ndarray) -> None:
    arr = np.asarray(pcm, dtype="<f4").reshape(-1)
    arr.tofile(str(path))


def list_input_devices() -> list[dict]:
    """All input-capable devices with a friendly, stable description."""
    result: list[dict] = []
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception:
        return result
    try:
        default_in = sd.default.device[0]
    except Exception:
        default_in = -1
    for index, dev in enumerate(devices):
        try:
            channels = int(dev.get("max_input_channels") or 0)
        except Exception:
            channels = 0
        if channels <= 0:
            continue
        try:
            host = hostapis[int(dev.get("hostapi", 0))].get("name", "")
        except Exception:
            host = ""
        result.append({
            "index": index,
            "name": str(dev.get("name", "Microphone")),
            "hostapi": str(host),
            "samplerate": int(round(float(dev.get("default_samplerate") or 48000))),
            "is_default": index == default_in,
            "channels": channels,
        })
    return result


def resample_to_16k(audio: np.ndarray, samplerate: int) -> np.ndarray:
    """Convert mono float audio at `samplerate` to 16 kHz float32.

    A short windowed-sinc low-pass runs first when downsampling (to suppress
    aliasing), then linear interpolation maps the samples to 16000 Hz.
    """
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return x
    try:
        sr = float(samplerate)
    except Exception:
        sr = float(TARGET_SR)
    if sr <= 0 or abs(sr - TARGET_SR) < 0.5:
        return np.ascontiguousarray(x, dtype=np.float32)
    y = x
    if sr > TARGET_SR:
        cutoff = 7600.0
        num_taps = 63
        n = np.arange(num_taps, dtype=np.float64) - (num_taps - 1) / 2.0
        fc = min(cutoff, sr * 0.45) / sr
        h = 2.0 * fc * np.sinc(2.0 * fc * n) * np.hamming(num_taps)
        h /= h.sum()
        y = np.convolve(x.astype(np.float64), h, mode="same").astype(np.float32)
    n_out = int(round(len(y) * TARGET_SR / sr))
    if n_out < 1:
        return np.zeros(0, dtype=np.float32)
    pos = np.arange(n_out, dtype=np.float64) * (sr / TARGET_SR)
    pos = np.minimum(pos, len(y) - 1)
    i0 = np.floor(pos).astype(np.int64)
    i1 = np.minimum(i0 + 1, len(y) - 1)
    frac = (pos - i0).astype(np.float32)
    out = y[i0] * (1.0 - frac) + y[i1] * frac
    return np.ascontiguousarray(out, dtype=np.float32)


class Recorder:
    """One-shot microphone recorder (start -> stop returns native-rate mono audio)."""

    def __init__(self, device: int | None = None):
        self.device = device
        self.samplerate = 0
        self.stream = None
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._level = 0.0
        self._frames = 0
        self._active = False
        self.last_status = ""
        self.last_exception: Exception | None = None

    def _callback(self, indata, frames, time_info, status) -> None:
        try:
            if status:
                self.last_status = str(status)
            if not self._active or frames <= 0:
                return
            mono = np.asarray(indata[:, 0], dtype=np.float32)
            mono = mono.copy()
            rms = float(np.sqrt(np.mean(np.square(mono, dtype=np.float64))))
            with self._lock:
                self._chunks.append(mono)
                self._frames += int(frames)
                # fast attack, slower decay for a smooth widget meter
                self._level = max(rms, self._level * 0.72)
        except Exception as exc:  # never let an exception escape a PortAudio callback
            self.last_exception = exc

    @property
    def level(self) -> float:
        with self._lock:
            return self._level

    @property
    def frames(self) -> int:
        with self._lock:
            return self._frames

    @property
    def active(self) -> bool:
        return bool(self._active and self.stream is not None and getattr(self.stream, "active", False))

    def _open(self, device, candidates) -> None:
        last_exc: Exception | None = None
        for sr in candidates:
            stream = None
            try:
                stream = sd.InputStream(
                    device=device, channels=1, samplerate=int(sr), dtype="float32",
                    blocksize=0, callback=self._callback,
                )
                stream.start()
                self.samplerate = int(sr)
                self.stream = stream
                return
            except Exception as exc:
                last_exc = exc
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        raise last_exc if last_exc else RuntimeError("could not open the microphone")

    def start(self) -> None:
        """Open the input stream; raises on failure (caller shows a Persian error)."""
        self._chunks = []
        self._frames = 0
        self._level = 0.0
        self._active = False
        self.last_status = ""
        self.last_exception = None
        self.stream = None

        info = None
        if self.device is not None:
            try:
                info = sd.query_devices(int(self.device), "input")
            except Exception:
                info = None
                self.device = None  # stale setting -> silently fall back to system default
        if info is None:
            info = sd.query_devices(kind="input")
        default_sr = int(round(float(info.get("default_samplerate") or 48000)))
        candidates: list[int] = []
        for sr in (default_sr, 48000, 44100, 16000):
            if sr not in candidates:
                candidates.append(sr)

        try:
            self._open(self.device, candidates)
        except Exception:
            if self.device is not None:
                # fall back to the default input device once
                self.device = None
                self._open(None, candidates)
            else:
                raise
        self._active = True

    def stop(self) -> tuple[np.ndarray, int]:
        """Stop capturing and return (mono float32 audio, native sample rate)."""
        with self._lock:
            self._active = False
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        with self._lock:
            chunks = self._chunks
            self._chunks = []
        sr = self.samplerate or TARGET_SR
        if chunks:
            audio = np.concatenate(chunks).astype(np.float32, copy=False)
        else:
            audio = np.zeros(0, dtype=np.float32)
        return audio, sr

    def abort(self) -> None:
        try:
            self.stop()
        except Exception:
            pass


if __name__ == "__main__":
    # quick self-test: list devices, open the default mic briefly, exercise resampling
    devs = list_input_devices()
    print("input devices:", len(devs))
    for d in devs:
        print("  ", d["index"], d["name"], "|", d["hostapi"], "|", d["samplerate"], "Hz", "*" if d["is_default"] else "")
    rec = Recorder()
    rec.start()
    import time
    time.sleep(1.0)
    frames_live = rec.frames
    audio, sr = rec.stop()
    print("captured", len(audio), "samples at", sr, "Hz; frames counter:", frames_live,
          "rms:", round(float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0.0, 5))
    up = resample_to_16k(audio, sr)
    print("resampled to", len(up), "samples @16k; expected", round(len(audio) * 16000 / sr) if sr else 0)
