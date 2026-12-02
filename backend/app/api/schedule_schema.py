"""The response model shared by every endpoint that can create a reminder or a scheduled task."""

from __future__ import annotations

from pydantic import BaseModel


class ScheduledConfirmation(BaseModel):
    """Something that was saved or scheduled, with the sentence ALFRED says for it (spoken apart from any reply)."""

    #: Stable per stored item ("reminder:42"): the browser says each key at most once, however often it arrives.
    key: str
    kind: str
    id: str
    text: str
    when: str | None = None
