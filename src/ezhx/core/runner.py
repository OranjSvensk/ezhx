"""Carry one run from its prompt to its ending."""

import threading
from collections.abc import Callable

from .model import EPHEMERAL, Approver, Decision, Event, HarnessError, RunSpec, Session
from .store import Store

CHECK_SECONDS = 0.5


def run(store: Store, spec: RunSpec, open_session: Callable[[RunSpec], Session], approver: Approver,
        show: Callable[[Event], None] = lambda event: None, began: Callable[[str], None] = lambda run_id: None,
        stop: threading.Event | None = None) -> str:
    """Run an agent until it ends, is paused or is stopped, by Ctrl+C or by setting "stop". Returns the run's ID."""
    if store.paused:
        raise HarnessError("The harness is paused. Resume it first.")

    def told():
        """Why it has to stop now, if it does."""
        return "Paused." if store.paused else "Stopped." if stop and stop.is_set() else None

    with store.running(spec) as run_id:
        began(run_id)
        saving = threading.Lock()  # the pause watcher writes to the log too

        def record(event):
            if event.kind not in EPHEMERAL:
                with saving:
                    store.log(run_id, event)  # saved before it is shown
            show(event)

        def end(status, detail=""):
            if store.finish(run_id, status, detail):
                record(Event("ended", {"status": status, "detail": detail}))

        session, watcher = None, None
        over, halted = threading.Event(), []  # why it was stopped, once it is

        def watch():
            while not over.is_set():
                if why := told():
                    halted.append(why)
                    try:
                        session.stop()
                    except Exception:
                        over.wait(CHECK_SECONDS)
                        continue  # still running, so try again
                    end("stopped", halted[0])
                    return
                over.wait(CHECK_SECONDS)

        try:
            record(Event("prompt", {"text": spec.prompt, **({"trusted": True} if spec.trusted else {}),
                                    **({"workforce": True} if spec.workforce else {}),
                                    **({"images": len(spec.images)} if spec.images else {}),
                                    **({"abilities": sorted(spec.abilities)} if spec.abilities else {}),
                                    **({"model": spec.model} if spec.model else {}), **({"effort": spec.effort} if spec.effort else {})}))
            session = open_session(spec)
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            status, detail = "failed", "The agent ended without finishing."
            for event in session.events():
                record(event)
                if event.kind == "approval_needed":
                    decision = _decide(spec, approver, event)
                    if halted or told():
                        break  # an answer given after a stop doesn't count
                    record(Event("approval_answered", {"id": event.data["id"], "allow": decision.allow, "note": decision.note}))
                    session.answer(event.data["id"], decision)
                elif event.kind in ("done", "failed"):
                    status, detail = event.kind, str(event.data.get("detail", ""))
                    break
            if halted or (status != "done" and told()):
                status, detail = "stopped", halted[0] if halted else told()
        except KeyboardInterrupt:
            status, detail = "stopped", "Stopped with Ctrl+C."
        except Exception as error:
            # Unknown errors give only their type, because their text could hold anything.
            status, detail = "failed", str(error) if isinstance(error, HarnessError) else type(error).__name__
            if halted:
                status, detail = "stopped", halted[0]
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
    if spec.mode == "read" and event.data.get("reads") is not True:  # these change none of the project's files, so you decide
        return Decision(False, "This run can only read.")
    decision = approver.ask(event)
    return decision if isinstance(decision, Decision) and decision.allow is True else Decision(False, getattr(decision, "note", ""))
