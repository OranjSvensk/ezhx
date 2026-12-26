"""Carry one run from its prompt to its ending."""

import threading
from collections.abc import Callable

from .model import Approver, Decision, Event, HarnessError, RunSpec, Session
from .store import Store

CHECK_SECONDS = 0.5


def run(store: Store, spec: RunSpec, open_session: Callable[[RunSpec], Session], approver: Approver,
        show: Callable[[Event], None] = lambda event: None) -> str:
    """Run an agent until it ends, is paused or is stopped with Ctrl+C. Returns the run's ID."""
    if store.paused:
        raise HarnessError("The harness is paused. Resume it first.")
    with store.running(spec) as run_id:
        saving = threading.Lock()  # the pause watcher writes to the log too

        def record(event):
            with saving:
                store.log(run_id, event)  # saved before it is shown
            show(event)

        def end(status, detail=""):
            if store.finish(run_id, status, detail):
                record(Event("ended", {"status": status, "detail": detail}))

        session, watcher = None, None
        over, pausing = threading.Event(), threading.Event()

        def watch():
            while not over.is_set():
                if store.paused:
                    pausing.set()
                    try:
                        session.stop()
                    except Exception:
                        over.wait(CHECK_SECONDS)
                        continue  # still running, so try again
                    end("stopped", "Paused.")
                    return
                over.wait(CHECK_SECONDS)

        try:
            record(Event("prompt", {"text": spec.prompt}))
            session = open_session(spec)
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            status, detail = "failed", "The agent ended without finishing."
            for event in session.events():
                record(event)
                if event.kind == "approval_needed":
                    decision = _decide(spec, approver, event)
                    if pausing.is_set() or store.paused:
                        break  # an answer given after a pause doesn't count
                    record(Event("approval_answered", {"id": event.data["id"], "allow": decision.allow, "note": decision.note}))
                    session.answer(event.data["id"], decision)
                elif event.kind in ("done", "failed"):
                    status, detail = event.kind, str(event.data.get("detail", ""))
                    break
            if pausing.is_set() or (status != "done" and store.paused):
                status, detail = "stopped", "Paused."
        except KeyboardInterrupt:
            status, detail = "stopped", "Stopped with Ctrl+C."
        except Exception as error:
            # Unknown errors give only their type, because their text could hold anything.
            status, detail = "failed", str(error) if isinstance(error, HarnessError) else type(error).__name__
            if pausing.is_set():
                status, detail = "stopped", "Paused."
        over.set()
        try:
            if session:
                session.stop()
        except Exception as error:
            status, detail = "failed", f"The agent may still be running ({type(error).__name__})."
        if watcher:
            watcher.join()
        end(status, detail)
        return run_id


def _decide(spec, approver, event):
    if spec.mode == "read":
        return Decision(False, "This run can only read.")
    decision = approver.ask(event)
    return decision if isinstance(decision, Decision) and decision.allow is True else Decision(False, getattr(decision, "note", ""))
