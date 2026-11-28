# Live Transcriber + AI Notes

Free, private, works offline. Nothing leaves your computer and nothing needs a subscription.

**What it does**
- Live transcription of your microphone (lectures) and/or computer audio (Zoom, Teams, videos), with timestamps. Words appear greyed as they're spoken, like live typing, then settle into the finished sentence
- Course materials per module: add the lecturer's slides/PDFs/Word files so names and jargon are spelled correctly, and notes and answers use them
- Saves the audio too: click any line in a transcript to replay it from that point
- Library of all your sessions by date and module, with search across everything
- Import an existing audio or video recording and transcribe it
- AI notes (summary, key points, definitions, examples, action items), plus optional live notes while you record
- Export to Word, PDF or Markdown (Notion imports Markdown)
- Translate notes/transcripts into other languages
- Speaker labels ("Speaker 1/2...", renameable), worked out offline from the saved audio
- "Ask your lectures": ask a question and get an answer from your own transcripts
- One-click updates from inside the app

Everything is saved in the `TranscribeNotes` folder in your home folder (one subfolder per session).

---

## Get the files right (important)
Download the **whole project as one ZIP** (GitHub: green **Code** button > **Download ZIP**), then **right-click the ZIP > Extract All** (Mac: double-click it). Run everything from inside the extracted folder (the one that contains `app.py`). Don't copy the `.bat` files out on their own.

## One-time setup

### 1. Python 3.12 (64-bit)
The app needs **64-bit Python 3.10, 3.11 or 3.12**. Newer versions (3.13, 3.14) don't work yet.
- Check: press the Windows key, type `cmd`, Enter, then `python --version`. (Mac: Terminal, `python3 --version`.)
- If it isn't 3.10 to 3.12, install Python 3.12 from https://www.python.org/downloads/release/python-31210/ (Windows: scroll to "Files", pick **Windows installer (64-bit)**; Mac: macOS 64-bit universal2 installer). On Windows tick **"Add python.exe to PATH"**. Keeping a newer Python installed too is fine.

### 2. Install the app's parts
- **Windows:** double-click `install_windows.bat`
- **Mac:** make the scripts runnable once: in Terminal type `chmod +x ` (with a space), drag `install_mac.command` and `start_mac.command` onto the window, press Enter. Then double-click `install_mac.command` (if macOS blocks it, right-click > Open).

This takes a few minutes and puts a **Live Transcriber** shortcut on your Desktop. The first time you press Start it also downloads the speech model (about 460 MB for "small").

### 3. Ollama (for notes, translation and questions)
Install from https://ollama.com and leave it running. Then in Terminal / Command Prompt run:

    ollama pull llama3.2:3b

(about 2 GB). With 16 GB RAM or more, `ollama pull qwen2.5:7b` gives better notes: type that name in the "Notes AI model" box.

### 4. Mac only: computer audio (Zoom, Teams, videos)
Macs can't record their own sound without a helper. Install the free **BlackHole 2ch** (https://existential.audio/blackhole/):
1. Open **Audio MIDI Setup** > **+** (bottom left) > **Create Multi-Output Device**.
2. Tick your speakers/headphones **and** BlackHole 2ch.
3. In System Settings > Sound > Output, choose that Multi-Output Device while recording.
4. In the app, BlackHole shows up as "computer audio".

Windows needs nothing extra. The microphone works on both (allow microphone access if asked).

---

## Using it

**Record tab**
1. Tick **Computer audio**, **Microphone**, or both. Type the **Module** (e.g. ACC201) so it's filed properly.
2. Press **Start**. Text appears after each pause in speech. Press **Stop** when done: the session opens in the Library.
3. Optional: **Live notes** (every 5/10/15 min) writes short notes while you record. It needs a fairly fast computer because the AI runs at the same time as the transcriber.
4. **Import audio/video file...** transcribes an existing recording (mp3, m4a, wav, mp4, mov...). Long files take a while.

**Live typing:** while you speak, the words heard so far appear greyed and "type out", then the finished sentence replaces them. It re-listens about once a second, which costs extra processing. On a slower computer use `base` or `tiny`, or untick "Live typing": the app also switches it off by itself if it can't keep up, and sentences still appear as before.

**Course materials tab (optional):** type the module name (the same one you use when recording, e.g. ACC201), press **Add files...** and pick the slides, PDFs, Word or PowerPoint files (scanned PDFs that are only pictures can't be read). The app finds the key terms on your computer and you can edit the list or press **Find more terms with AI** (needs Ollama). From then on, recordings for that module use those terms to spell things correctly, **Make notes** uses them too, and **Ask your lectures** can quote the slides as well as your transcripts.

**Library tab**
- Pick a session on the left. Search box = search every transcript.
- **Make notes**, then edit them in the Notes tab if you like (they save automatically).
- **Translate** turns the notes (or the transcript if there are no notes yet) into another language.
- **Export** to Word, PDF or Markdown. Notion: choose Markdown, then in Notion use Import > Markdown.
- Click any line of a transcript to hear it again from there (needs the audio saved; every session recorded here has it).

**Speaker labels:** open a session and press **Label speakers**. It listens to the saved audio and tags each line "Speaker 1", "Speaker 2"... (first time it downloads about 35 MB, no account needed). Type how many people spoke if you know (it's more accurate), then rename "Speaker 1" to a real name. It works best with clear, separate voices; if two people talk over each other, or one line contains both voices, it picks the main speaker.

**Ask your lectures tab**: type a question, choose one session or all, press Ask. Answers list which session and time they came from.

**Accuracy/speed:** `small` is the default. If it mishears words try `turbo` (or `distil-large-v3`, English only): more accurate but needs a stronger computer and downloads 1-1.5 GB. If the text lags, use `base` or `tiny`. Speaking clearly and keeping the mic close helps more than any setting. Type names/jargon into **Course terms** to get them spelled right more often.

**Updating:** if the app shows "A new version is available", press **Update now**, then close and reopen the app. Your recordings are never touched. (Updates need the project page on GitHub to be public. If it's private, download the ZIP again instead.)

## Where is my data?
Click **Where is my data?** or **Open data folder** at the bottom of the app. Everything stays on your computer:

| What | Windows | Mac |
|---|---|---|
| Recordings, transcripts, notes, translations, course materials, settings, speaker-label models | `C:\Users\<you>\TranscribeNotes` | `/Users/<you>/TranscribeNotes` |
| Speech-recognition models (downloaded once) | `C:\Users\<you>\.cache\huggingface\hub` | `/Users/<you>/.cache/huggingface/hub` |
| Notes AI models (Ollama) | `C:\Users\<you>\.ollama\models` | `/Users/<you>/.ollama/models` |
| The app itself | the folder you extracted | the folder you unzipped |

Inside `TranscribeNotes`: one folder per session (named by date and module) holding `audio.wav`, `transcript.txt`, `segments.json`, `notes.md` and any translations; a `projects` folder with your course materials per module; `models` (speaker labels) and `settings.json`. To back everything up, copy the `TranscribeNotes` folder.

**Adding and deleting in the Library:** **Add recording...** transcribes an audio/video file into the library (and asks which module it belongs to). **Add transcript...** adds an existing transcript or notes file (.txt, .md, .docx, .pdf): it has no audio or timestamps, but you can still search it, make notes, translate, export and ask questions about it. **Delete** moves the session to the Recycle Bin (Windows) or Trash (Mac), so you can restore it from there. To change a session's title or module, edit the boxes above the transcript and press **Save details**.

## If something goes wrong
- *No computer audio option on Mac:* BlackHole isn't installed, or restart the app after installing.
- *"Ollama isn't running":* open the Ollama app and try again.
- *Choppy or delayed text:* use a smaller accuracy/speed option and close other heavy apps.
- Only record lectures and meetings where recording is allowed; check your school's policy and tell people on calls.
