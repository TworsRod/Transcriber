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
