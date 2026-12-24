# Live Transcriber + AI Notes

Free, private, works offline. Nothing leaves your computer and nothing needs a subscription.

**What it does**
- Notes-first, minimal window: one Start button, notes write themselves when you stop
- Live transcription of your microphone (lectures) and/or computer audio (Zoom, Teams, videos), with timestamps. Words appear greyed as they're spoken, like live typing, then settle into the finished sentence
- Course materials per module: add the lecturer's slides/PDFs/Word files so names and jargon are spelled correctly, and notes and answers use them
- Saves the audio too: click any line in a transcript to replay it from that point
- Player with a back-10-seconds button and 1x / 1.5x / 2x speed
- Library of all your sessions by date and module, with search across everything
- Import an existing audio or video recording and transcribe it
- AI notes (summary, key points, definitions, examples, action items), plus optional live notes while you record
- Export to Word, PDF or Markdown (Notion imports Markdown)
- Translate notes/transcripts into other languages
- Revision tools: flashcards and practice questions made from a note, with an Anki export
- Timestamped typed notes: points you type while recording are stamped with the time, and tapping one later replays that moment
- Saved prompts: write an instruction once (revision pack, formula list...) and run it on one note or a whole module
- Note styles you can edit or add (worked example, case study...), chosen per note
- Speaker labels ("Speaker 1/2...", renameable), worked out offline from the saved audio
- "Ask your lectures": ask a question and get an answer from your own transcripts
- One-click updates from inside the app

Everything is saved in the `TranscribeNotes` folder in your home folder (one subfolder per session).

---

## Get the files right (important)
Download the **whole project as one ZIP** (GitHub: green **Code** button > **Download ZIP**), then **right-click the ZIP > Extract All** (Mac: double-click it). Run everything from inside the extracted folder (the one that contains `app.py`). Don't copy the `.bat` files out on their own.

## Easiest way: the ready-to-run download

On the project's **Releases** page (right-hand side of the GitHub page), download `LiveTranscriber-...-windows.zip` (or `-mac.zip` for Macs with an Apple chip), unzip it and double-click **Live Transcriber.bat** (Mac: **Live Transcriber.command**). It brings its own Python, so there's nothing else to install. Updating from inside the app works the same as below.

Extra features (Word/PDF/PowerPoint export, speaker labels, YouTube links, phone mic, slide capture and so on) are small free downloads that the app offers the first time you use them. They go inside the app's folder only.

## One-time setup

### 1. Python 3.12 (64-bit)
The app needs **64-bit Python 3.10, 3.11 or 3.12**. Newer versions (3.13, 3.14) don't work yet.
- Check: press the Windows key, type `cmd`, Enter, then `python --version`. (Mac: Terminal, `python3 --version`.)
- If it isn't 3.10 to 3.12, install Python 3.12 from https://www.python.org/downloads/release/python-31210/ (Windows: scroll to "Files", pick **Windows installer (64-bit)**; Mac: macOS 64-bit universal2 installer). On Windows tick **"Add python.exe to PATH"**. Keeping a newer Python installed too is fine.

### 2. Install the app's parts
- **Windows:** double-click `install_windows.bat`
- **Mac:** make the scripts runnable once: in Terminal type `chmod +x ` (with a space), drag `install_mac.command` and `start_mac.command` onto the window, press Enter. Then double-click `install_mac.command` (if macOS blocks it, open System Settings > Privacy & Security, scroll down to Security, press **Open Anyway** next to the message about that file, then double-click it again).

This takes a few minutes and puts a **Live Transcriber** shortcut on your Desktop. The first time you press Start it also downloads the speech model (about 460 MB for "small").

### 3. Ollama (for notes, translation and questions)
Install from https://ollama.com and leave it running. Then in Terminal / Command Prompt run:

    ollama pull llama3.2:3b

(about 2 GB). With 16 GB RAM or more, `ollama pull qwen2.5:7b` gives better notes: type that name in the "Notes AI model" box.

### 4. Mac only: computer audio (Zoom, Teams, videos)
On macOS 14.2 or later the app can record the Mac's own sound: tick **Computer audio** on the Home page. This is new, so try it on a video before a lecture that matters. If macOS asks whether Terminal may record system audio, choose Allow. If nothing is heard, open System Settings > Privacy & Security > Screen & System Audio Recording, add Terminal under **System Audio Recording Only**, then quit Terminal and open the app again.

The older way still works, and older Macs need it. Install the free **BlackHole 2ch** (https://existential.audio/blackhole/):
1. Open **Audio MIDI Setup** > **+** (bottom left) > **Create Multi-Output Device**.
2. Tick your speakers/headphones **and** BlackHole 2ch.
3. In System Settings > Sound > Output, choose that Multi-Output Device while recording.
4. In the app, BlackHole shows up as "computer audio". With both ways available, Home lets you pick one.

Windows needs nothing extra. The microphone works on both (allow microphone access if asked).

---

## Using it

Open **Live Transcriber** from your Desktop. It opens in its own clean window (using Edge or Chrome that's already on your computer; any other browser works too). Closing the window quits the app.

1. Press **Start recording**. Under the button it says what it will listen to (microphone by default). Press **Change** to add **Computer audio** (Zoom, Teams, videos) or to file the note under a **Module**.
2. Words appear greyed as they're spoken, then settle into sentences in the **Transcript** tab.
3. Press **Stop**. The notes write themselves (needs Ollama) and stream onto the page.
4. Click a time in the transcript to replay the audio from that point.

Each note has **Notes** and **Transcript** tabs, plus **Write notes** (once there are notes, **Edit**), **Share** (Word, PDF, Markdown for Notion, copy) and **More** (Rewrite notes, Improve transcript, Translate, Label speakers, Delete). **Ask about this note** at the bottom answers from your transcripts. **Ask your notes** (bottom left) searches everything. **Modules** is where you add a lecturer's slides so names and jargon are spelled right. **Settings** holds everything else: language, speech model, AI model, live notes, updates, help.

The speech model is picked automatically for your computer. If text lags, Settings > Accuracy and speed > choose `base` or `tiny`; for more accuracy on a strong computer try `turbo`.

**Note style:** pick Lecture (adds likely exam points), Seminar, Tutorial or Meeting under Change before recording, or per note next to Write notes.
**Your own notes:** while recording, type points in the Notes tab. They're merged into the finished notes.
**Crash-safe:** audio is saved to disk every few seconds. If the app or computer dies mid-lecture, the audio and text so far are recovered the next time you open it.
**Speaker names** you type are remembered per module as suggestions. **Battery:** unplugged laptops get gentler live typing (Settings). The speech model is double-checked for speed after your first recording.

**Reliability:** Settings > Test my setup checks mic, computer audio, Ollama and speed in plain words. While recording, a level meter shows sound is coming in, and you get a warning if nothing is heard in the first 10 seconds. Long lectures (over about 2,500 words) get part-by-part notes plus an overall summary on top.
**Privacy and storage:** Settings shows what's stored and how big it is, can delete audio older than 30 days (keeping text), and can wipe everything (you must type DELETE). The window title and red dot show whenever it's recording.

**While recording:** **Flag this** (or Alt+F) marks "this will be tested"; flagged moments are starred in the transcript and made sure to appear in the notes. **What did I miss?** gives a short recap of the last few minutes. Alt+R starts/stops, Alt+P pauses/resumes (also in the corner icon's menu), Alt+N jumps to your own notes, Alt+/ searches (Option on a Mac).
**Search** finds words across every transcript and jumps to that lecture at that time. **Share > Deadlines to calendar (.ics)** turns dated tasks in your notes into a calendar file. **More > Notes history** restores earlier versions after a rewrite.

**Accuracy:** More > Improve transcript re-listens to the saved audio with a bigger model after the lecture. Double-click any transcript line to fix a word; the app remembers the fix for that module and corrects it automatically next time. Settings has a Singapore English (Singlish) preset and a Reduce background noise option.

**Settings extras:** the notes-AI box now suggests the best model for your memory and downloads it in one click. Display has text size, high contrast and the animated home-screen glow. You can back up your notes to a folder (OneDrive, iCloud Drive, USB) automatically after each recording. First launch shows a short Getting ready checklist.

**Add a recording or transcript:** the links under the Start button transcribe an audio/video file (mp3, m4a, wav, mp4, mov...) or add a text/Word/PDF transcript to your notes.

**Updating:** Settings > Check for updates > Update now, then quit and reopen. Your notes are never touched. The app only offers versions that passed its automatic tests, and if an update ever leaves the screen blank it offers to go back to the old one. (Needs the GitHub project to be public. If it's private, download the ZIP again, extract it over the old folder and run `install_windows.bat` / `install_mac.command`.)

## Speed

Since v2.6 the app cuts the wait before a line appears in noisy rooms (about 7 s down to about 2 s in my test), drops duplicate text when mic and speaker pick up the same speech, switches to a quicker mode if transcribing falls behind, frees the speech model's memory when idle, and keeps long transcripts smooth. `tests/bench.py` and `tests/ui_bench.js` measure it.

## Slide capture (optional, off by default)

Turn on "Capture the lesson's slides" before recording. The app finds the Zoom or Teams window by itself (or another program that is playing the lesson's sound) and saves a picture of **that one window** whenever the slide changes. It never captures your screen or other windows, so browsing elsewhere is not recorded. If the window is minimised or closed it stops and waits; it never falls back to the screen. If the lesson plays in a browser tab it shows a heads-up, and it pauses whenever you switch to another tab. Pictures are saved only inside that note's folder and are deleted with the note. On a Mac, allow Screen Recording for the app in System Settings the first time.

## What the app connects to
Nothing is paid, and there are no accounts, ads or trackers. The window uses only fonts already on your computer and no outside styles, scripts or icons. The only outside connections are:
- **Your own computer:** the app window talks to the app (127.0.0.1) and the app talks to Ollama (127.0.0.1). This never leaves the machine.
- **GitHub:** the version check when the app opens (can be switched off in Settings) and Update now. Also the one-off 35 MB speaker-label models.
- **Hugging Face:** the speech model, downloaded once. After that it loads from disk with no internet.
- **Your Wi-Fi, only if you use your phone as a microphone:** the app opens a private page on your own network for a few minutes. It needs a one-time link, accepts one phone, and refuses anything that isn't on your local network. Sharing stops when you press Stop sharing or after 45 idle minutes. Nothing goes through the internet.
- **YouTube:** only when you paste a lecture link. The audio is downloaded from YouTube, then transcribed on this computer.
- **Ollama's library:** only when you download an AI model.
- **PyPI (where Python add-ons come from):** while running the installer, and when you press Install on an add-on (Word, PDF or PowerPoint export, YouTube, speaker labels, the corner icon).
If you ever see a page like userstyles.org or Stylish, it comes from a browser extension in your own browser, not from this app.

## Privacy and safety
Your notes, audio, slides and settings live only in the `TranscribeNotes` folder on your computer, plus the backup folder if you choose one (for example your own OneDrive). The app has no telemetry, no crash reporting and no accounts. The version check sends nothing about you. The app window only listens on your own computer and needs a one-time key that is created each time you open it, so other programs and websites can't read your notes. This public code contains no personal information, and `.gitignore` plus an automatic test stop recordings, notes, settings and personal paths from ever being committed.
One thing outside the app: the window is opened with Edge or Chrome. Those are made by Microsoft and Google, and their own settings decide what they send. The app uses a separate, signed-out profile for its window.

## Where is my data?
Settings > Your data shows this and opens the folder. Everything stays on your computer:

| What | Windows | Mac |
|---|---|---|
| Recordings, transcripts, notes, translations, course materials, settings, speaker-label models | `C:\Users\<you>\TranscribeNotes` | `/Users/<you>/TranscribeNotes` |
| Speech-recognition models (downloaded once) | `C:\Users\<you>\.cache\huggingface\hub` | `/Users/<you>/.cache/huggingface/hub` |
| Notes AI models (Ollama) | `C:\Users\<you>\.ollama\models` | `/Users/<you>/.ollama/models` |
| The app itself | the folder you extracted | the folder you unzipped |

Inside `TranscribeNotes`: one folder per session (named by date and module) holding `audio.wav`, `transcript.txt`, `segments.json`, `notes.md` and any translations; a `projects` folder with your course materials per module; `models` (speaker labels) and `settings.json`. To back everything up, copy the `TranscribeNotes` folder.

**Adding and deleting in the Library:** **Add recording...** transcribes an audio/video file into the library (and asks which module it belongs to). **Add transcript...** adds an existing transcript or notes file (.txt, .md, .docx, .pdf): it has no audio or timestamps, but you can still search it, make notes, translate, export and ask questions about it. **Delete** moves the session to the Recycle Bin (Windows) or Trash (Mac), so you can restore it from there. To change a session's title or module, edit the boxes above the transcript and press **Save details**.

## If something goes wrong
- *No computer audio option on Mac:* your macOS is older than 14.2 and BlackHole isn't installed (restart the app after installing it).
- *"Ollama isn't running":* open the Ollama app and try again.
- *Choppy or delayed text:* use a smaller accuracy/speed option and close other heavy apps.
- Only record lectures and meetings where recording is allowed; check your school's policy and tell people on calls.

**Run the tests (for developers):** `python -m pip install -r requirements-extras.txt pytest` once, then `python -m pytest -q tests`. They need no microphone, speech model or Ollama.
