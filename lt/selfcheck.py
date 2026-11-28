"""A quiet check shortly after the app opens: if one of its parts has stopped loading, put it back. At most once a day."""
import time

from . import repair

DAY = 24 * 3600


def run(state, now=None):
    """Returns the names of broken parts it tried to fix ([] if all is well or it already checked today)."""
    now = now if now is not None else time.time()
    if now - float(state.settings.get("selfcheck_at", 0) or 0) < DAY:
        return []
    state.settings["selfcheck_at"] = now
    state.save_settings()
    try:
        bad = repair.broken()
    except Exception:
        return []
    if not bad or state.recording:
        return []
    state.hub.publish("toast", level="info", text="Part of the app wasn't working, so I'm fixing it in the background.")

    def fn(progress):
        try:
            text = repair.run(progress)
        except RuntimeError:
            state.hub.publish("toast", level="error", text="Something in the app isn't working and I couldn't fix it by myself. Open Settings > Advanced > Repair the app when you're online.")
            raise
        state.hub.publish("toast", level="info", text="Fixed. Close the app and open it again to finish.")
        return text
    state.start_job("repair", "", fn)
    return bad
