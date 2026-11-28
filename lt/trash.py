"""Delete safely: move to the Recycle Bin (Windows) / Trash (Mac) so it can be restored."""
import shutil
from pathlib import Path


def move_to_trash(path):
    """Returns True if moved to the Recycle Bin/Trash, False if that wasn't possible (nothing deleted)."""
    path = Path(path)
    try:
        from send2trash import send2trash
        send2trash(str(path))
        return not path.exists()
    except Exception:
        return False


def delete_forever(path):
    shutil.rmtree(path, ignore_errors=True)
    return not Path(path).exists()


# ---- delete with a short "Undo": the note waits in a holding folder, then goes to the Recycle Bin/Trash
def _hold(root):
    return Path(root) / ".pending_delete"


def hold(folder, root):
    """Move a note aside so it can be brought back for a few seconds. Returns its name."""
    folder, hold_dir = Path(folder), _hold(root)
    hold_dir.mkdir(parents=True, exist_ok=True)
    dest = hold_dir / folder.name
    if dest.exists():
        flush(root)
    folder.rename(dest)
    return folder.name


def restore(name, root):
    src, back = _hold(root) / name, Path(root) / name
    if not src.is_dir() or back.exists() or "/" in name or "\\" in name or name.startswith("."):
        return False
    src.rename(back)
    return True


def flush(root):
    """Send everything waiting to the Recycle Bin/Trash. If that isn't possible the note is put back, so nothing is lost."""
    hold_dir = _hold(root)
    if not hold_dir.is_dir():
        return
    for d in list(hold_dir.iterdir()):
        if not move_to_trash(d) and d.exists():
            back = Path(root) / d.name
            if not back.exists():
                d.rename(back)
