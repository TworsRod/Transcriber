"""Audio helpers: finding devices, cutting speech into chunks, WAV files, playback."""
import os
import sys
import wave

import numpy as np

from . import mactap
from .config import SAMPLE_RATE


def _ole32():
    import ctypes
    return ctypes.windll.ole32


def com_init():
    """Windows audio needs COM switched on in every thread that uses it. The web server answers each request on a new thread,
    so without this, listing devices fails with error 0x800401f0 and 'Computer audio' records nothing.
    soundcard switches COM on itself in the thread that first imports it and treats 'already on' as an error, so it is always
    imported first, here, before this thread's own switch-on."""
    if sys.platform != "win32":
        return
    try:
        import_soundcard()
        _ole32().CoInitializeEx(None, 0)  # 0 = multithreaded; 'already on' answers are harmless and ignored
    except Exception:
        pass


def import_soundcard():
    import soundcard as sc  # imported late so the app can show a friendly error
    return sc


VIRTUAL_INPUTS = ("blackhole", "loopback", "soundflower", "ishowu")  # free/paid virtual cables a Mac can record from


def blocksize(n):
    """The Mac's audio layer (soundcard/CoreAudio) refuses blocksizes over 512. record(numframes=...) can still ask for more at once."""
    return min(n, 512) if sys.platform == "darwin" else n


def list_sources():
    """Return (computer_audio_sources, microphones) as {label: soundcard device}."""
    sc = import_soundcard()
    com_init()
    computer, mics = {}, {}
    try:  # Windows can record its own speakers ('loopback') with no extra software; Macs can't, so skip it there
        speakers = [] if sys.platform == "darwin" else list(sc.all_speakers())
        try:  # the speaker you actually listen through goes first, so it is picked by default
            default = sc.default_speaker().name
            speakers.sort(key=lambda sp: sp.name != default)
        except Exception:
            pass
        for spk in speakers:
            computer[f"{spk.name} (computer audio)"] = sc.get_microphone(spk.name, include_loopback=True)
    except Exception as e:
        print(f"Couldn't list computer audio devices: {e}", file=sys.stderr)  # goes to the shareable log
    mic_list = list(sc.all_microphones(include_loopback=False))
    try:
        default_mic = sc.default_microphone().name
        mic_list.sort(key=lambda m: m.name != default_mic)
    except Exception:
        pass
    for m in mic_list:
        mics[m.name] = m
    virtual = [(n, m) for n, m in mics.items() if any(k in n.lower() for k in VIRTUAL_INPUTS)]  # Mac: BlackHole etc. show up as an input
    virtual.sort(key=lambda nm: "blackhole" not in nm[0].lower())  # BlackHole first, so it is the default pick
    for name, m in virtual:
        computer[f"{name} (computer audio)"] = m
    if sys.platform == "darwin" and mactap.supported():  # macOS can record its own sound; after BlackHole, so that stays the default
        computer[mactap.LABEL] = mactap.TapSource()
    if sys.platform == "darwin" and not computer:
        print(f"Mac: no BlackHole-style input among {len(mics)} input devices. Install BlackHole 2ch, then quit and reopen the app.", file=sys.stderr)
    return computer, mics


def moved_output(dev):
    """If Windows now plays through a different speaker than the one being recorded, return the loopback device for it."""
    try:
        sc = import_soundcard()
        name = sc.default_speaker().name
        if name != dev.name:
            return sc.get_microphone(name, include_loopback=True)
    except Exception:
        pass
    return None


def _speech_spans(x):
    """[(start, end)] sample ranges of talking in x, from the voice detector that comes with faster-whisper. None if it can't run."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        x = x * min(0.7 / (float(np.abs(x).max()) or 1.0), 12.0)  # bring a far-off, quiet voice up first
        opts = VadOptions(threshold=0.35, min_silence_duration_ms=100, speech_pad_ms=0, min_speech_duration_ms=0)
        return [(t["start"], t["end"]) for t in get_speech_timestamps(x.astype(np.float32), opts)]
    except Exception:
        return None


def load_detector():
    """Load the voice detector before a recording starts: loading it at the first cut would stall that capture thread."""
    _speech_spans(np.zeros(SAMPLE_RATE, dtype=np.float32))


class Segmenter:
    """Cuts the live audio into chunks at real pauses in the talking, listened for with a voice detector, so a fan or a busy
    room doesn't count as talking and a quiet speaker doesn't count as silence. Without the detector it goes by loudness:
    it learns how loud the background is and treats anything near that level as a pause."""

    def __init__(self, min_s=4.0, max_s=14.0, pause_s=0.6, silence_rms=0.006):
        self.buf = np.zeros(0, dtype=np.float32)
        self.consumed = 0  # samples already handed out (or dropped) before buf
        self.min_n = int(min_s * SAMPLE_RATE)
        self.max_n = int(max_s * SAMPLE_RATE)
        self.pause_n = int(pause_s * SAMPLE_RATE)
        self.silence_rms = silence_rms
        self.hist = []        # recent loudness of each block, to learn the background level
        self.flushed = False  # set whenever the buffer was cut (even if the chunk was silent)

    def threshold(self):
        """Loudness below which we call it a pause."""
        if len(self.hist) < 16:
            return self.silence_rms
        h = np.sort(np.asarray(self.hist))
        floor, hi = float(h[int(len(h) * 0.2)]), float(h[int(len(h) * 0.9)])
        return max(self.silence_rms, min(floor * 2.2, floor + 0.4 * (hi - floor)))

    def _paused(self):
        """Has nobody been talking for the last `pause_s` seconds? A long piece settles for half that, to end before the limit."""
        need = self.pause_n if len(self.buf) < 8 * SAMPLE_RATE else self.pause_n // 2
        tail = self.buf[-(need + SAMPLE_RATE):]  # a second before the pause, so the detector has something to compare
        spans = _speech_spans(tail)
        if spans is None:
            return self._rms(self.buf[-need:]) < self.threshold()
        return all(end <= len(tail) - need for _, end in spans)

    @staticmethod
    def _rms(x):
        return float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0

    def peek(self):
        """Snapshot of the speech so far in the current (unfinished) chunk, for live typing."""
        if len(self.buf) < int(SAMPLE_RATE * 0.8):
            return None
        if self._rms(self.buf[-SAMPLE_RATE:]) < self.threshold():
            return None
        return self.consumed / SAMPLE_RATE, self.buf.copy()

    def feed(self, block):
        """Add audio; return (start_seconds, chunk) to transcribe, or None."""
        self.buf = np.concatenate([self.buf, block])
        self.hist.append(self._rms(block))
        del self.hist[:-160]  # about the last 20 s
        if len(self.buf) < self.min_n:
            return None
        if self._paused():
            return self.flush()
        if len(self.buf) >= self.max_n:  # no pause for a long stretch: cut where it's quietest, not through the middle of a word
            return self.flush(self._quiet_point())
        return None

    def _quiet_point(self):
        """The quietest 50 ms of the last 3 seconds (a sample count into the buffer)."""
        win = SAMPLE_RATE // 20
        if len(self.buf) < 4 * SAMPLE_RATE:
            return len(self.buf)
        look = self.buf[-3 * SAMPLE_RATE:-win]
        quiet = np.sqrt((look[:len(look) // win * win].reshape(-1, win) ** 2).mean(axis=1))
        return len(self.buf) - 3 * SAMPLE_RATE + int(quiet.argmin()) * win + win // 2

    def flush(self, upto=None):
        """Hand out the buffered audio (or just the first `upto` samples of it; the rest starts the next chunk)."""
        n = len(self.buf) if upto is None else upto
        chunk, self.buf = self.buf[:n], self.buf[n:]
        self.flushed = True
        start = self.consumed / SAMPLE_RATE
        self.consumed += len(chunk)
        if len(chunk) < SAMPLE_RATE * 0.5:
            return None
        if self._rms(chunk) < self.threshold() * 0.5:
            return None
        return start, chunk


class EchoCanceller:
    """Takes the computer's own sound out of the microphone, so the mic hears you and not the speakers.
    The computer audio (what the speakers play) is the reference: an adaptive filter learns how that sound
    reaches the mic (delay, room, speaker) and subtracts it. Frequency-domain partitioned NLMS, plain numpy, no downloads.
    Reference and mic are paired by sample count; the filter covers about 64 ms of 'mic ahead' up to ~450 ms of delay."""
    B, P, LEAD = 512, 16, 2   # block size, partitions (P*B = 512 ms filter), blocks the reference runs ahead of the mic

    def __init__(self, mu=0.5):
        import threading
        self.mu = mu
        self.W = np.zeros((self.P, self.B + 1), dtype=np.complex128)
        self.Xh = np.zeros_like(self.W)
        self.pw = np.full(self.B + 1, 1e-3)
        self.prev = np.zeros(self.B, dtype=np.float32)
        self.rbuf = np.zeros(0, dtype=np.float32)
        self.mbuf = np.zeros(0, dtype=np.float32)
        self.primed = False
        self.lock = threading.Lock()

    def push_ref(self, block):
        with self.lock:
            self.rbuf = np.concatenate([self.rbuf, np.asarray(block, dtype=np.float32)])

    def process(self, block):
        """Feed one block of microphone audio; returns the cleaned audio that is ready (may be shorter or empty at first)."""
        with self.lock:
            self.mbuf = np.concatenate([self.mbuf, np.asarray(block, dtype=np.float32)])
            return self._drain(final=False)

    def flush(self):
        with self.lock:
            out = self._drain(final=True)
            rest, self.mbuf = self.mbuf, np.zeros(0, dtype=np.float32)
            return np.concatenate([out, rest])

    def _ref_block(self, final):
        B = self.B
        if len(self.rbuf) >= B:
            x, self.rbuf = self.rbuf[:B], self.rbuf[B:]
            return x
        if final or len(self.mbuf) > SAMPLE_RATE * 0.75:  # the reference isn't arriving: carry on without it rather than stall the mic
            return np.zeros(B, dtype=np.float32)
        return None

    def _drain(self, final):
        B, out = self.B, []
        while not self.primed:  # let the reference get LEAD blocks ahead first
            if len(self.rbuf) < B * self.LEAD and not final and len(self.mbuf) <= SAMPLE_RATE * 0.75:
                return np.zeros(0, dtype=np.float32)
            for _ in range(self.LEAD):
                self._push_spectrum(self._ref_block(True))
            self.primed = True
        while len(self.mbuf) >= B:
            x = self._ref_block(final)
            if x is None:
                break
            d, self.mbuf = self.mbuf[:B], self.mbuf[B:]
            out.append(self._step(x, d))
        return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)

    def _push_spectrum(self, x):
        X = np.fft.rfft(np.concatenate([self.prev, x]))
        self.prev = x
        self.Xh = np.roll(self.Xh, 1, axis=0)
        self.Xh[0] = X
        return X

    def _step(self, x, d):
        B = self.B
        X = self._push_spectrum(x)
        y = np.fft.irfft((self.W * self.Xh).sum(0))[B:]
        e = d - y.astype(np.float32)
        self.pw = 0.9 * self.pw + 0.1 * np.abs(X) ** 2
        if float(np.dot(x, x)) > 1e-6 * B:  # nothing playing: nothing to learn from
            E = np.fft.rfft(np.concatenate([np.zeros(B), e]))
            grad = np.conj(self.Xh) * E / (self.P * self.pw + 1e-6)
            g = np.fft.irfft(grad, axis=1)
            g[:, B:] = 0  # keep the filter causal within each partition
            self.W += self.mu * np.fft.rfft(g, axis=1)
        if float(np.dot(e, e)) > 1.2 * float(np.dot(d, d)) + 1e-9:  # never let a confused filter make the mic worse
            return d
        return e


def open_wav_writer(path):
    w = wave.open(str(path), "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SAMPLE_RATE)
    return w


def write_block(w, block):
    w.writeframes((np.clip(block, -1, 1) * 32767).astype("<i2").tobytes())


def flush_wav(w):
    """Push recorded audio to disk now, so a crash or power cut loses seconds, not the lecture."""
    f = getattr(w, "_file", None)
    if f is not None:
        f.flush()
        os.fsync(f.fileno())


def repair_wav(path):
    """Fix the header of a WAV the app never got to close (the length fields are still zero)."""
    size = os.path.getsize(path)
    if size <= 44:
        return False
    data = (size - 44) // 2 * 2
    with open(path, "r+b") as f:
        f.truncate(44 + data)
        f.seek(4)
        f.write((36 + data).to_bytes(4, "little"))
        f.seek(40)
        f.write(data.to_bytes(4, "little"))
    return True


def write_wav(path, samples):
    w = open_wav_writer(path)
    try:
        write_block(w, np.asarray(samples, dtype=np.float32))
    finally:
        w.close()


def mix_wavs(paths, out_path):
    """Combine several mono 16 kHz WAVs into one (sums them, clipped). Deletes the inputs, but only once the mix is complete,
    so a crash half-way never leaves a short audio.wav standing in for the real recording."""
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return False
    if len(paths) == 1:
        os.replace(paths[0], out_path)
        return True
    side = str(out_path) + ".part"
    readers = [wave.open(str(p), "rb") for p in paths]
    out = open_wav_writer(side)
    try:
        step = SAMPLE_RATE * 30
        while True:
            blocks = [np.frombuffer(r.readframes(step), dtype="<i2").astype(np.float32) / 32768 for r in readers]
            n = max(len(b) for b in blocks)
            if n == 0:
                break
            mix = np.zeros(n, dtype=np.float32)
            for b in blocks:
                mix[:len(b)] += b
            write_block(out, mix)
    except BaseException:
        out.close()
        try:
            os.remove(side)
        except OSError:
            pass
        raise
    finally:
        for r in readers:
            r.close()
    out.close()
    os.replace(side, out_path)
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass
    return True


def wav_duration(path):
    with wave.open(str(path), "rb") as r:
        return r.getnframes() / r.getframerate()


def denoise(x, strength=1.5, floor=0.2):
    """Light spectral gating: learns the steady background (fans, hum, aircon) from the quietest
    moments and turns it down. Speech passes through. Stays in numpy, so nothing extra to install."""
    n, hop = 512, 128
    if len(x) < n * 4:
        return x
    win = np.hanning(n).astype(np.float32)
    pad = np.pad(x, (n, n))
    frames = np.lib.stride_tricks.sliding_window_view(pad, n)[::hop] * win
    spec = np.fft.rfft(frames, axis=1)
    mag = np.abs(spec)
    noise = np.percentile(mag, 15, axis=0)
    gain = np.clip(1 - strength * noise / np.maximum(mag, 1e-8), floor, 1.0)
    gain = np.apply_along_axis(lambda g: np.convolve(g, np.ones(3) / 3, mode="same"), 0, gain)  # smooth over time
    out = np.zeros(len(pad), dtype=np.float32)
    norm = np.zeros(len(pad), dtype=np.float32)
    clean = np.fft.irfft(spec * gain, n=n, axis=1).astype(np.float32) * win
    for i, fr in enumerate(clean):
        out[i * hop:i * hop + n] += fr
        norm[i * hop:i * hop + n] += win ** 2
    return (out / np.maximum(norm, 1e-6))[n:n + len(x)]
