# Live Transcriber + AI Notes

Free, private, works offline. Nothing leaves your computer and nothing needs a subscription.

- **Speech to text:** faster-whisper (open-source Whisper)
- **Clean notes:** Ollama running a small free AI model on your own computer
- **Works on:** Windows and Mac

Transcripts and notes are saved in a folder called `TranscribeNotes` in your home folder, one subfolder per session.

---

## Get the files right (important)
Download the **whole project as one ZIP** (GitHub: green **Code** button > **Download ZIP**), then **right-click the ZIP > Extract All** (Mac: double-click it). Open the extracted folder (it contains `app.py`, `README.md` and the `.bat`/`.command` files). Run everything from inside that folder. Don't copy the `.bat` files out on their own or run them from inside the ZIP, or the app can't find `app.py`.

## One-time setup

### 1. Install Python 3.12 (64-bit)
The app needs **64-bit Python 3.10, 3.11 or 3.12**. Newer versions (3.13, 3.14) don't work yet, because some parts aren't available for them.
- Check what you have: press the Windows key, type `cmd`, Enter, then type `python --version` and Enter. (Mac: open Terminal and type `python3 --version`.)
- If it's not 3.10 to 3.12, install Python 3.12 from https://www.python.org/downloads/release/python-31210/ (Windows: scroll to "Files", pick **Windows installer (64-bit)**; Mac: macOS 64-bit universal2 installer). On Windows, tick **"Add python.exe to PATH"**. Keeping a newer Python installed too is fine: the installer picks the right one.

### 2. Install the app's parts
- **Windows:** double-click `install_windows.bat`
- **Mac:** open Terminal once and run `chmod +x ~/path/to/folder/*.command`
  (easiest: type `chmod +x ` then drag the `install_mac.command` and `start_mac.command` files onto the Terminal window, press Enter). Then double-click `install_mac.command`. If macOS blocks it, right-click > Open.

This takes a few minutes. The first time you press Start, the app also downloads the speech model (about 150 MB for "base").

### 3. Install Ollama (for the notes)
Download from https://ollama.com, install it and leave it running. Then open Terminal (Mac) or Command Prompt (Windows) and run:

    ollama pull llama3.2:3b

That's the default notes model (about 2 GB). If you have 16 GB of RAM or more, `ollama pull qwen2.5:7b` gives better notes: type that model name into the "Notes model" box in the app.

### 4. Mac only: capture computer audio (Zoom, Teams, videos)
Macs can't record their own sound without a helper. Install the free **BlackHole 2ch** (https://existential.audio/blackhole/).
1. Open **Audio MIDI Setup** > click **+** (bottom left) > **Create Multi-Output Device**.
2. Tick your speakers/headphones **and** BlackHole 2ch.
3. In System Settings > Sound > Output, choose that Multi-Output Device while recording.
4. In the app, BlackHole shows up as "computer audio".

Windows needs nothing extra: it records your speakers directly.
The microphone works on both with no extra setup (allow microphone access when macOS asks).

---

## Using it

1. Open the app (`start_windows.bat` or `start_mac.command`).
2. Tick **Computer audio** (Zoom/Teams/videos), **Microphone** (in-person lectures), or both.
3. Press **Start**. Text appears every few seconds, after each pause in speech.
4. Press **Stop** when done, then **Make notes**. Notes are saved as `notes.md` next to `transcript.txt`.

**Accuracy/speed:** the default is `small`, a good balance on a normal laptop. If it mishears words, try `turbo` (or `distil-large-v3` for English only): noticeably more accurate, but it needs a stronger computer and downloads about 1-1.5 GB the first time. If the text lags behind the speaker, go down to `base` or `tiny`. `medium` is slow on most laptops. Speak clearly and keep the mic close: that helps accuracy more than any setting.

**Course terms:** type names and jargon the lecturer uses (e.g. `IFRS 16, depreciation, SFRS(I)`) into the box and the app will spell them correctly more often.

**Translation:** tick "Translate speech into English" and set the language to what's being spoken. This only translates *into English*.

## If something goes wrong
- *No computer audio option on Mac:* BlackHole isn't installed, or restart the app after installing.
- *"Ollama isn't running":* open the Ollama app and try again.
- *Choppy or delayed text:* use a smaller accuracy/speed option, and close other heavy apps.
- Please only record lectures and meetings where recording is allowed; check your school's policy and tell people on calls.
