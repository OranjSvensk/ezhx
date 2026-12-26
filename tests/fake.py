"""A pretend agent. It needs no sign-in and sends nothing to a model."""
import queue

from harness.core.model import Decision, Event


class FakeSession:
    """Plays back a script. After an approval request it waits for the answer, as a real agent would."""

    def __init__(self, *script, hang=False):
        self.script, self.hang = script, hang
        self.answers, self.stopped = [], 0
        self._inbox = queue.Queue()

    def events(self):
        for event in self.script:
            if self.stopped:
                return
            if isinstance(event, BaseException):
                raise event
            yield event
            if event.kind == "approval_needed" and self._inbox.get(timeout=10) is None:
                return
        if self.hang:
            self._inbox.get(timeout=10)

    def answer(self, request_id, decision):
        self.answers.append((request_id, decision))
        self._inbox.put(decision)

    def stop(self):
        self.stopped += 1
        self._inbox.put(None)


class FakeApprover:
    def __init__(self, reply=Decision(True), before=lambda: None):
        self.reply, self.before, self.asked = reply, before, []

    def ask(self, event):
        self.asked.append(event)
        self.before()
        return self.reply


ASK = Event("approval_needed", {"id": "a1", "tool": "Edit"})
DONE = Event("done")
