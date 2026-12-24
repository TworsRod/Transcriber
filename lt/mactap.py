"""The Mac's own sound ("computer audio") through a Core Audio process tap, macOS 14.2 or later: no BlackHole needed.

The app starts `python -m lt.mactap`, a helper that makes the tap and writes what it hears to stdout as 16 kHz mono float32,
so a crash inside Apple's audio code can't take the app down. It stops when its stdin closes, and macOS removes its tap and
private device with it however it ends. `python -m lt.mactap --check [seconds]` tries it alone and prints what macOS answers.

Only Apple's frameworks, through ctypes (AudioHardware.h, AudioHardwareTapping.h, CATapDescription.h). Without the
"System Audio Recording Only" permission every call still succeeds, but the tap hears exact zeros."""
import collections
import ctypes
import os
import platform
import signal
import subprocess
import sys
import threading
import time
import traceback
import uuid

import numpy as np

from .config import APP_DIR, SAMPLE_RATE

LABEL = "Mac sound (new) (computer audio)"  # short, because it also names the speaker in exports
ALLOW = ("open System Settings > Privacy & Security > Screen & System Audio Recording, add Terminal under System Audio Recording "
         "Only, then quit Terminal and open the app again.")
SILENT_HINT = f"No sound from your Mac so far. If something is playing, let Terminal record it: press Stop, {ALLOW}"
UTF8 = 0x08000100  # kCFStringEncodingUTF8


def supported():
    """Core Audio taps arrived in macOS 14.2."""
    if sys.platform != "darwin":
        return False
    parts = platform.mac_ver()[0].split(".")
    return parts[0].isdigit() and (int(parts[0]), int(parts[1]) if len(parts) > 1 else 0) >= (14, 2)


def _cc(code):  # Apple's four-character constants
    return int.from_bytes(code.encode("ascii"), "big")


class _Address(ctypes.Structure):  # AudioObjectPropertyAddress
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


class _Format(ctypes.Structure):  # AudioStreamBasicDescription
    _fields_ = [("rate", ctypes.c_double), ("format_id", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("bytes_per_packet", ctypes.c_uint32), ("frames_per_packet", ctypes.c_uint32), ("bytes_per_frame", ctypes.c_uint32),
                ("channels", ctypes.c_uint32), ("bits", ctypes.c_uint32), ("reserved", ctypes.c_uint32)]


class _Buffer(ctypes.Structure):  # AudioBuffer
    _fields_ = [("channels", ctypes.c_uint32), ("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


class _BufferList(ctypes.Structure):  # AudioBufferList; the array really holds `count` buffers
    _fields_ = [("count", ctypes.c_uint32), ("buffers", _Buffer * 1)]


# AudioDeviceIOProc: device, now, input, input time, output, output time, client data
IOProc = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_uint32, *[ctypes.c_void_p] * 6)


def read_buffers(address):
    """[(channels, bytes)] copied from the AudioBufferList at this address."""
    if not address:
        return []
    out = []
    for i in range(ctypes.c_uint32.from_address(address).value):
        b = _Buffer.from_address(address + _BufferList.buffers.offset + i * ctypes.sizeof(_Buffer))
        if b.data and b.size:
            out.append((b.channels, ctypes.string_at(b.data, b.size)))
    return out


def to_mono(buffers):
    """One channel out of float32 buffers, interleaved or one per channel."""
    parts = [np.frombuffer(data, np.float32).reshape(-1, max(1, channels)).mean(axis=1) for channels, data in buffers]
    if not parts:
        return np.zeros(0, np.float32)
    n = min(map(len, parts))
    return np.mean([p[:n] for p in parts], axis=0, dtype=np.float32)


class Resampler:
    """Any sample rate to 16 kHz, block by block: a windowed-sinc low-pass, then linear interpolation."""

    def __init__(self, rate):
        self.step = rate / SAMPLE_RATE
        width = max(1.0, self.step)
        n = int(32 * width) | 1
        taps = np.sinc((np.arange(n) - n // 2) * 0.9 / width) * np.hamming(n)
        self.taps = (taps / taps.sum()).astype(np.float32)
        self.tail = np.zeros(n - 1, np.float32)  # input the filter still needs
        self.buf = np.zeros(0, np.float32)       # filtered input not yet turned into output
        self.pos = 0.0

    def process(self, x):
        if len(x):
            joined = np.concatenate([self.tail, x])
            self.tail = joined[-len(self.tail):]
            self.buf = np.concatenate([self.buf, np.convolve(joined, self.taps, "valid")])
        count = max(0, int((len(self.buf) - 2 - self.pos) // self.step) + 1)
        at = self.pos + self.step * np.arange(count)
        i = at.astype(np.int64)
        out = self.buf[i] + (self.buf[i + 1] - self.buf[i]) * (at - i)
        self.pos += self.step * count
        used = min(int(self.pos), len(self.buf))
        self.buf, self.pos = self.buf[used:], self.pos - used
        return out.astype(np.float32)


def pump(blocks, write, stop, clock=time.monotonic):
    """Turns what the callback queued into 16 kHz samples. With nothing playing there may be nothing queued, so the gap is
    filled with silence: the sample count stays in step with the clock, which line times and echo cancelling rely on."""
    start, written, heard_at = clock(), 0, float("-inf")
    rate = resampler = None
    while not stop.wait(0.02):
        parts = [np.zeros(0, np.float32)]
        while blocks:
            block_rate, buffers = blocks.popleft()
            if block_rate != rate:
                rate, resampler = block_rate, Resampler(block_rate)
            parts.append(resampler.process(to_mono(buffers)))
        now, sound = clock(), np.concatenate(parts)
        if len(sound):
            heard_at = now
        # 0.1 s of leeway, as sound arrives a little after it was made; more before touching a stream that is flowing
        behind = int((now - start) * SAMPLE_RATE) - SAMPLE_RATE // 10 - written - len(sound)
        if behind > (SAMPLE_RATE // 4 if now - heard_at < 0.2 else 0):
            sound = np.concatenate([np.zeros(behind, np.float32), sound])
        if len(sound):
            write(sound)
            written += len(sound)


class TapError(RuntimeError):
    pass


def _log(text):
    try:
        print(f"mactap: {text}", file=sys.stderr, flush=True)
    except OSError:  # the app has gone; carry on tidying up
        pass


def status_text(status):
    """An OSStatus, with its four letters when Apple made it out of them."""
    code = (status & 0xFFFFFFFF).to_bytes(4, "big")
    return f"{status} '{code.decode()}'" if all(32 <= c < 127 for c in code) else str(status)


def _status(what, status):
    _log(f"{what}: OSStatus {status_text(status)}")
    return status


def _check(what, status):
    if _status(what, status):
        raise TapError(f"macOS couldn't {what} (error {status_text(status)})")


class _Mac:
    """The few C and Objective-C calls used here, with their exact argument types."""

    def __init__(self):
        P, u32, i32, long = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32, ctypes.c_long
        ids, address, refs = ctypes.POINTER(u32), ctypes.POINTER(_Address), ctypes.POINTER(P)
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")  # registers NSArray
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for lib, name, args, result in (
                (ca, "AudioObjectGetPropertyDataSize", [u32, address, u32, P, ids], i32),
                (ca, "AudioObjectGetPropertyData", [u32, address, u32, P, ids, P], i32),
                (ca, "AudioObjectSetPropertyData", [u32, address, u32, P, u32, P], i32),
                (ca, "AudioHardwareCreateProcessTap", [P, ids], i32),
                (ca, "AudioHardwareDestroyProcessTap", [u32], i32),
                (ca, "AudioHardwareCreateAggregateDevice", [P, ids], i32),
                (ca, "AudioHardwareDestroyAggregateDevice", [u32], i32),
                (ca, "AudioDeviceCreateIOProcID", [u32, IOProc, P, refs], i32),
                (ca, "AudioDeviceStart", [u32, P], i32),
                (ca, "AudioDeviceStop", [u32, P], i32),
                (ca, "AudioDeviceDestroyIOProcID", [u32, P], i32),
                (cf, "CFStringCreateWithCString", [P, ctypes.c_char_p, u32], P),
                (cf, "CFStringGetCString", [P, ctypes.c_char_p, long, u32], ctypes.c_bool),
                (cf, "CFNumberCreate", [P, long, P], P),
                (cf, "CFArrayCreate", [P, refs, long, P], P),
                (cf, "CFDictionaryCreate", [P, refs, refs, long, P, P], P),
                (cf, "CFRelease", [P], None),
                (objc, "objc_getClass", [ctypes.c_char_p], P),
                (objc, "sel_registerName", [ctypes.c_char_p], P)):
            function = getattr(lib, name)
            function.argtypes, function.restype = args, result
        self.ca, self.cf, self.objc = ca, cf, objc
        # Core Audio reports changes through the main run loop unless told not to, and this helper runs none.
        nothing = ctypes.c_void_p()
        _status("use Core Audio's own notification thread", ca.AudioObjectSetPropertyData(
            1, _Address(_cc("rnlp"), _cc("glob"), 0), 0, None, ctypes.sizeof(nothing), ctypes.byref(nothing)))

    def send(self, obj, selector, restype=ctypes.c_void_p, *typed):
        """[obj selector...]. objc_msgSend must be called through the method's own prototype: Apple silicon passes
        arguments to a variadic function differently."""
        prototype = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *[t for t, _ in typed])
        return prototype(("objc_msgSend", self.objc))(obj, self.objc.sel_registerName(selector), *[v for _, v in typed])

    def tap_description(self):
        """A CATapDescription for the stereo mix of every app's sound (none excluded). The caller releases it."""
        cls = self.objc.objc_getClass(b"CATapDescription")
        if not cls:
            raise TapError("this macOS has no audio taps")
        nothing = self.send(self.objc.objc_getClass(b"NSArray"), b"array")
        description = self.send(self.send(cls, b"alloc"), b"initStereoGlobalTapButExcludeProcesses:",
                                ctypes.c_void_p, (ctypes.c_void_p, nothing))
        if not description:
            raise TapError("macOS wouldn't describe the audio tap")
        self.send(description, b"setPrivate:", None, (ctypes.c_bool, True))  # seen by this process only
        return description

    def get(self, obj, selector, ctype, scope="glob"):
        """One property of a Core Audio object."""
        value = ctype()
        self._read(obj, selector, scope, ctypes.c_uint32(ctypes.sizeof(value)), ctypes.byref(value))
        return value

    def get_ids(self, obj, selector, scope):
        """A property that is a list of object ids."""
        size = ctypes.c_uint32()
        status = self.ca.AudioObjectGetPropertyDataSize(obj, _Address(_cc(selector), _cc(scope), 0), 0, None, size)
        if status:
            raise TapError(f"macOS couldn't list '{selector}' (error {status_text(status)})")
        ids = (ctypes.c_uint32 * (size.value // 4))()
        if len(ids):
            self._read(obj, selector, scope, size, ids)
        return list(ids)

    def _read(self, obj, selector, scope, size, into):
        status = self.ca.AudioObjectGetPropertyData(obj, _Address(_cc(selector), _cc(scope), 0), 0, None, size, into)
        if status:
            raise TapError(f"macOS couldn't read '{selector}' (error {status_text(status)})")

    def get_text(self, obj, selector):
        ref = self.get(obj, selector, ctypes.c_void_p).value
        if not ref:
            raise TapError(f"macOS gave no '{selector}'")
        text = ctypes.create_string_buffer(512)
        ok = self.cf.CFStringGetCString(ref, text, len(text), UTF8)
        self.cf.CFRelease(ref)
        if not ok:
            raise TapError(f"macOS gave an unreadable '{selector}'")
        return text.value.decode("utf-8")

    def default_output(self):
        return self.get(1, "dOut", ctypes.c_uint32).value  # 1: the system object

    def output_without_microphone(self, device):
        """The output device's UID, or None when it also records (its microphone would end up in the computer audio)."""
        return None if not device or self.get_ids(device, "stm#", "inpt") else self.get_text(device, "uid ")

    def cf_object(self, value):
        """A CoreFoundation copy of a str, int, list or dict. The caller releases it."""
        cf = self.cf
        if isinstance(value, str):
            return cf.CFStringCreateWithCString(None, value.encode("utf-8"), UTF8)
        if isinstance(value, int):
            return cf.CFNumberCreate(None, 3, ctypes.byref(ctypes.c_int32(value)))  # 3: kCFNumberSInt32Type
        is_dict = isinstance(value, dict)
        keys = [self.cf_object(k) for k in value] if is_dict else []
        items = [self.cf_object(v) for v in (value.values() if is_dict else value)]
        array = ctypes.c_void_p * len(items)

        def keeper(name):  # the address of CoreFoundation's "retain what you hold" callbacks
            return ctypes.addressof(ctypes.c_char.in_dll(cf, name))
        if is_dict:
            made = cf.CFDictionaryCreate(None, array(*keys), array(*items), len(items),
                                         keeper("kCFTypeDictionaryKeyCallBacks"), keeper("kCFTypeDictionaryValueCallBacks"))
        else:
            made = cf.CFArrayCreate(None, array(*items), len(items), keeper("kCFTypeArrayCallBacks"))
        for ref in keys + items:  # the container holds its own reference now
            cf.CFRelease(ref)
        return made


class Capture:
    """One running tap: the tap, a private aggregate device that carries it, and the callback that reads that device."""

    def __init__(self, blocks):
        self.mac = _Mac()
        self.blocks = blocks  # gets (sample rate, [(channels, bytes)]) from each callback
        self.tap = self.device = self.proc = None
        self.output, self.rate = 0, 0.0
        self._callback = IOProc(self._heard)  # must live as long as Core Audio may call it

    def _heard(self, device, now, data, *_):
        self.blocks.append((self.rate, read_buffers(data)))  # on Core Audio's thread: copy and leave
        return 0

    def open(self):
        mac = self.mac
        self.output = mac.default_output()
        description = mac.tap_description()
        tap = ctypes.c_uint32()
        status = mac.ca.AudioHardwareCreateProcessTap(description, ctypes.byref(tap))
        mac.send(description, b"release", None)
        _check("create the tap", status)
        self.tap = tap.value
        uid = mac.get_text(self.tap, "tuid")
        try:
            self._start(uid)
        except TapError as e:  # if a device made of the tap alone won't run, try one that also holds the output device
            output = mac.output_without_microphone(self.output)
            if not output:
                raise
            _log(f"{e}; trying again with the output device added")
            self._stop()
            self._start(uid, output)

    def _start(self, tap_uid, output=None):
        mac = self.mac
        wanted = {"uid": f"LiveTranscriber-{uuid.uuid4()}", "name": "Transcriber computer audio", "private": 1,
                  "taps": [{"uid": tap_uid, "drift": 1}]}  # drift: keeps the tap in step with the device's clock
        if output:
            wanted.update(master=output, subdevices=[{"uid": output}])
        settings = mac.cf_object(wanted)
        device, proc = ctypes.c_uint32(), ctypes.c_void_p()
        status = mac.ca.AudioHardwareCreateAggregateDevice(settings, ctypes.byref(device))
        mac.cf.CFRelease(settings)
        _check("create the tap's device", status)
        self.device = device.value
        for _ in range(50):  # a new device can take a moment to show its stream
            made = self._input_format()
            if made:
                break
            time.sleep(0.02)
        else:
            raise TapError("the tap's device has no input stream")
        _log(f"format: {made.rate:.0f} Hz, {made.channels} channels, {made.bits} bits, flags {made.flags:#x}")
        if made.format_id != _cc("lpcm") or made.bits != 32 or made.flags & 3 != 1:  # float, not big-endian
            raise TapError("the tap gives an unexpected audio format")
        self.rate = made.rate
        _check("add the callback", mac.ca.AudioDeviceCreateIOProcID(self.device, self._callback, None, ctypes.byref(proc)))
        self.proc = proc
        _check("start recording", mac.ca.AudioDeviceStart(self.device, proc))

    def _input_format(self):
        streams = self.mac.get_ids(self.device, "stm#", "inpt")
        return self.mac.get(streams[-1], "sfmt", _Format) if streams else None

    def changed(self):
        """True when macOS switched to another output or sample rate, so the tap should be made again."""
        try:
            made = self._input_format()
            return self.mac.default_output() != self.output or not made or made.rate != self.rate
        except TapError:
            return True

    def _stop(self):
        ca = self.mac.ca
        if self.proc is not None:
            _status("stop", ca.AudioDeviceStop(self.device, self.proc))
            _status("remove the callback", ca.AudioDeviceDestroyIOProcID(self.device, self.proc))
            self.proc = None
        if self.device is not None:
            _status("destroy the tap's device", ca.AudioHardwareDestroyAggregateDevice(self.device))
            self.device = None

    def close(self):
        self._stop()
        if self.tap is not None:
            _status("destroy the tap", self.mac.ca.AudioHardwareDestroyProcessTap(self.tap))
            self.tap = None


def _until_closed(stop):  # the app closes our stdin to stop us, and the system closes it if the app dies
    try:
        while os.read(0, 4096):
            pass
    except OSError:
        pass
    stop.set()
    time.sleep(5)
    os._exit(3)  # still here: a Core Audio call is stuck. Leave anyway; macOS removes the tap with the process.


def _write(sound, stop):
    data = sound.astype("<f4").tobytes()
    try:
        while data:
            data = data[os.write(1, data):]
    except OSError:  # the app has gone
        stop.set()


def main(args):
    """The helper process. Exit code 0, or 3 with a last "mactap: error: ..." line."""
    if not supported():
        _log("error: needs macOS 14.2 or later")
        return 3
    stop = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: stop.set())
    blocks = collections.deque(maxlen=3000)  # about half a minute, if nothing takes them
    check = args[:1] == ["--check"]
    if not check:  # silence starts flowing at once, even if opening the tap blocks
        threading.Thread(target=_until_closed, args=(stop,), daemon=True).start()
        threading.Thread(target=pump, args=(blocks, lambda x: _write(x, stop), stop), daemon=True).start()
    tap = None
    try:
        tap = Capture(blocks)
        tap.open()
        _log("ready")
        if check:
            stop.wait(float(args[1]) if len(args) > 1 else 3.0)
        while not check and not stop.wait(1.0):
            if tap.changed():
                _log("the sound output changed, making the tap again")
                tap.close()
                tap.open()
    except Exception as e:  # the edge of the process: report it to the app and leave
        if not isinstance(e, TapError):
            traceback.print_exc()
        _log(f"error: {e}")
        return 3
    finally:
        stop.set()
        if tap:
            tap.close()
    if check:
        heard = np.concatenate([np.zeros(0, np.float32)] + [to_mono(b) for _, b in blocks])
        _log(f"{len(blocks)} callbacks, {len(heard)} frames at {tap.rate:.0f} Hz, "
             f"loudest sample {np.abs(heard).max(initial=0):.4f}")
    return 0


class _Helper:
    """The helper process seen from the app, used as a recorder: `with` it, then record()."""

    START_WAIT = 10.0  # Python and then the tap need a moment
    STALL_WAIT = 5.0   # it writes every 20 ms, silence included
    KEEP = SAMPLE_RATE * 4 * 60  # bytes: at most a minute, while nobody reads

    def __init__(self, command):
        self.proc = subprocess.Popen(command, cwd=str(APP_DIR), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.buf, self.more = bytearray(), threading.Condition()
        self.ended = self.opened = False
        self.channels, self.skip = 1, 0
        self.error = ""
        self.settled = threading.Event()  # the tap is open, or the helper has given up
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._read_sound, self._read_log)]
        for t in self.threads:
            t.start()
        self.settled.wait(self.START_WAIT)

    def _read_sound(self):
        while True:
            chunk = self.proc.stdout.read1(65536)
            with self.more:
                self.ended = not chunk
                self.buf += chunk
                if len(self.buf) > self.KEEP:
                    del self.buf[:(len(self.buf) - self.KEEP) // 4 * 4]  # whole samples only
                self.more.notify_all()
            if not chunk:
                return

    def _read_log(self):
        for raw in self.proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            print(line, file=sys.stderr)  # goes to the shareable log
            if line == "mactap: ready":
                self.opened = True
                self.settled.set()
            elif line.startswith("mactap: error: "):
                self.error = line[len("mactap: error: "):]
        self.settled.set()

    def _why(self):
        self.threads[1].join(1)  # let the last words arrive
        return self.error or "the Mac sound helper stopped"

    def __enter__(self):
        # A helper still busy opening the tap (macOS may be asking for permission) is left to it: it sends silence meanwhile.
        if self.settled.is_set() and not self.opened:
            why = self._why()
            self.close()
            raise RuntimeError(why)
        with self.more:
            del self.buf[:len(self.buf) // 4 * 4]  # what piled up since prepare()
        # A microphone takes about 0.25 s to open: leave out as much, so the echo canceller finds the two level.
        self.skip = SAMPLE_RATE // 4 * 4
        return self

    def record(self, numframes=SAMPLE_RATE // 8):
        with self.more:
            self.more.wait_for(lambda: self.ended or len(self.buf) >= self.skip + numframes * 4, self.STALL_WAIT)
            end = self.skip + numframes * 4
            if len(self.buf) < end:
                raise RuntimeError(self._why())
            data = bytes(self.buf[self.skip:end])
            del self.buf[:end]
            self.skip = 0
        return np.frombuffer(data, "<f4").reshape(-1, 1).repeat(self.channels, axis=1)

    def close(self):
        try:
            self.proc.stdin.close()  # asks the helper to remove the tap and leave
            self.proc.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        for t in self.threads:
            t.join(1)
        self.proc.stdout.close()
        self.proc.stderr.close()

    def __exit__(self, *exc):
        self.close()


class TapSource:
    """The Mac's own sound as a recording source that looks like a soundcard device: .name, .recorder(...).record(n)."""
    name = "Mac sound"
    silent_hint = SILENT_HINT  # what to tell the student if it hears nothing at all

    def __init__(self, command=None):
        self.command = command or [sys.executable, "-m", "lt.mactap"]
        self._ready = None

    def prepare(self):
        """Start the helper ahead of recorder(). Opening a tap takes a moment, and the echo canceller lines the microphone
        up with this source sample by sample, so the two should start together."""
        self.close()
        try:
            self._ready = _Helper(self.command)
        except OSError:
            pass  # recorder() tries again, and its caller reports what is wrong

    def close(self):
        if self._ready:
            self._ready.close()
            self._ready = None

    def recorder(self, samplerate=SAMPLE_RATE, channels=1, blocksize=None):
        if samplerate != SAMPLE_RATE:
            raise ValueError(f"the Mac sound tap records at {SAMPLE_RATE} Hz")
        helper, self._ready = self._ready or _Helper(self.command), None
        helper.channels = channels
        return helper


def listen(seconds=3.0):
    """For "Test my setup": opens the tap and returns the loudest quarter second it heard (RMS, to compare with
    engine.Engine.SILENT). Exactly 0.0 means nothing was playing, or Terminal isn't allowed to record system audio (say
    ALLOW then), so play a sound meanwhile. Raises RuntimeError, with the reason, if the tap can't start."""
    with TapSource().recorder() as rec:
        return max(float(np.sqrt(np.mean(rec.record(SAMPLE_RATE // 4) ** 2))) for _ in range(max(1, int(seconds * 4))))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
