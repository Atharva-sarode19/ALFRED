"""
Workspace images: which image a request is about.

Images uploaded in the Workspace panel are held by the Phase 6 `ImageStore` (same validation, retention and
caps; never on disk) but stay addressable, so the user can upload once and ask about them in later turns, by
typing or by voice. Nothing here calls a model or adds a pipeline: when a turn refers to Workspace images they
are attached to the user's message exactly like images from the Type composer, and the Phase 6 path takes over
(visual window, guidance, follow-ups, strict permissions, workflows).

Which images are meant is decided here, deterministically, from the user's own words (typed, or transcribed
from speech) and the Workspace state -- never from anything inside an image. File names are matched here and
shown to the user, but never sent to the model. In order:

1. explicit ids (the Workspace "Ask" button);
2. file names mentioned in the request ("the router screenshot");
3. position: "the first image", "the second one", "the latest screenshot";
4. the images selected in the Workspace ("the image I selected", or any request while one is selected);
5. the only image, or all of them when the request asks for that many ("compare the two images");
6. "that diagram": the Workspace image most recently used in this conversation.

Anything else that could mean more than one image gets a short clarification instead of a guess; the next
reply ("the second one", "the router one", or selecting it in the Workspace) completes the original request.
A question about images already in view with no Workspace cue ("what does the part on the right do?") is a
follow-up and is left to the conversation, as in Phase 6.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.agent.confirmation import Verdict, interpret_reply, is_short_reply
from app.services.llm import ImagePart, Message, Role
from app.vision.store import StoredImage

if TYPE_CHECKING:  # pragma: no cover
    from app.agent.state import ConversationState

#: Images the Workspace holds at once (the store's own caps still apply on top).
MAX_WORKSPACE_IMAGES = 20

STAGE = "workspace_image"
CHOICE_STAGE = "workspace_image_choice"

ALL = -1  # "all the images"

_VISUAL_SINGULAR = {
    "image", "picture", "pic", "photo", "photograph", "screenshot", "screengrab", "screencap", "diagram", "chart",
    "graph", "schematic", "drawing", "sketch", "snapshot", "flowchart", "infographic", "illustration",
}
_VISUAL_PLURAL = {word + ("es" if word.endswith("ch") else "s") for word in _VISUAL_SINGULAR}
_VISUAL = _VISUAL_SINGULAR | _VISUAL_PLURAL
_DOCUMENT_WORDS = {"document", "documents", "doc", "docs", "pdf", "pdfs", "docx", "txt"}
_UPLOAD_WORDS = {"uploaded", "upload", "uploads", "added"}
_SELECTED_WORDS = {"selected", "highlighted"}
_DEICTIC_WORDS = {"this", "that", "these", "those"}
_OTHER_WORDS = {"other", "another"}
_COMPARE_WORDS = {"compare", "comparing", "comparison", "difference", "differences", "differ"}
_GROUP_WORDS = {"both": 2, "all": ALL, "every": ALL}
_NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "2": 2, "3": 3, "4": 4, "5": 5}
_NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}
_ORDINALS = {
    "first": 0, "1st": 0, "oldest": 0, "earliest": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2,
    "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "last": -1, "latest": -1, "newest": -1, "recent": -1,
}
#: Words in a file name that say nothing about which image it is.
_GENERIC_NAME_WORDS = {
    "img", "image", "images", "pic", "pics", "picture", "photo", "file", "copy", "untitled", "new", "final",
    "the", "and", "for", "with", "from", "png", "jpg", "jpeg", "webp", "gif", "dsc", "pxl",
}
_EXTENSION = re.compile(r"\.(?:png|jpe?g|webp|gif)$", re.IGNORECASE)


@dataclass
class WorkspaceChoice:
    """ALFRED asked which Workspace image(s) a request meant; the next reply picks from `candidates`."""

    request: str
    candidates: list[str]
    want: int = 1


@dataclass
class WorkspaceTurn:
    """What the Workspace contributes to one chat turn."""

    #: Workspace images this turn is about.
    images: list[StoredImage] = field(default_factory=list)
    #: Images to attach to the user's message (empty when they are already the ones in view).
    attach: list[ImagePart] = field(default_factory=list)
    #: The text to send to the agent instead of the user's message (a clarification answer: original request + reply).
    message: str | None = None
    #: Answer the user directly with this (a clarification, or "no images") instead of running the agent.
    reply: str | None = None
    #: Trace step for the Activity panel (shown to the user only).
    stage: str = STAGE
    note: str | None = None
    choice: WorkspaceChoice | None = None


def display_stem(name: str) -> str:
    return _EXTENSION.sub("", name).strip() or name


def _words(text: str) -> list[str]:
    text = re.sub(r"\bscreen[\s-]+(shot|grab|cap)(s?)\b", r"screen\1\2", (text or "").lower())
    return re.findall(r"[a-z0-9]+", text.replace("\u2019", "'").replace("'", ""))


def _singular(word: str) -> str:
    if word in _VISUAL_PLURAL:
        return word[:-2] if word.endswith("ches") else word[:-1]
    return word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word


def name_tokens(name: str) -> set[str]:
    stem = re.sub(r"([a-z])([A-Z])", r"\1 \2", display_stem(name))
    words = re.findall(r"[a-z0-9]+", stem.lower())
    return {_singular(w) for w in words if len(w) >= 3 and not w.isdigit() and w not in _GENERIC_NAME_WORDS}


def _near(words: list[str], index: int, targets: set[str], span: int = 2) -> bool:
    return any(w in targets for w in words[index + 1 : index + 1 + span])


def _count(words: list[str], *, choosing: bool = False) -> int | None:
    """How many images the request asks for, when it says so: 'the two screenshots', 'both images', 'all of them'."""
    for i, word in enumerate(words):
        if word in _NUMBERS and _near(words, i, _VISUAL_PLURAL):
            return _NUMBERS[word]
        if word in _GROUP_WORDS and (choosing or i == len(words) - 1 or _near(words, i, _VISUAL_PLURAL | {"of", "them", "my", "the"})):
            return _GROUP_WORDS[word]
    return None


def _ordinal(words: list[str], *, choosing: bool = False) -> int | None:
    """'the first image', 'the second one', 'the most recent screenshot' (any ordinal when answering a clarification)."""
    for i, word in enumerate(words):
        if word not in _ORDINALS:
            continue
        before = words[max(0, i - 2) : i]
        if choosing or "the" in before or "my" in before or _near(words, i, _VISUAL | {"one", "upload", "uploaded"}):
            return _ORDINALS[word]
    return None


def _name_matches(words: list[str], images: list[StoredImage]) -> tuple[list[StoredImage], bool]:
    """Images whose file name the request mentions. `decisive`: some mentioned word names exactly one image."""
    said = {_singular(w) for w in words}
    hits = {img.id: name_tokens(img.name) & said for img in images}
    matched = [img for img in images if hits[img.id]]
    if not matched:
        return [], False
    unique = [img for img in matched if any(sum(t in hits[o.id] for o in matched) == 1 for t in hits[img.id])]
    return (unique, True) if unique else (matched, False)


def _in_view(history: list[Message]) -> list[ImagePart]:
    return [image for message in history for image in message.images if image.data]


def _latest_view(history: list[Message]) -> list[ImagePart]:
    """Images on the most recent user message that has any still available."""
    for message in reversed(history):
        if message.role == Role.USER and any(image.data for image in message.images):
            return [image for image in message.images if image.data]
    return []


def _recent_workspace(history: list[Message], workspace: list[StoredImage]) -> list[StoredImage]:
    """The Workspace images of the most recent user message that used any (the most recently referenced)."""
    for message in reversed(history):
        if message.role != Role.USER:
            continue
        used = [img for img in workspace if any(img.part is image for image in message.images)]
        if used:
            return used
    return []


def _held(images: list[StoredImage], parts: list[ImagePart]) -> bool:
    return bool(images) and all(any(img.part is part for part in parts) for img in images)


def _names(images: list[StoredImage]) -> str:
    names = [display_stem(img.name) for img in images]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _how_many(count: int) -> str:
    return _NUMBER_WORDS.get(count, str(count))


# ---------------------------------------------------------------- turn planning
def use_images(images: list[StoredImage], history: list[Message], *, reuse: bool = True) -> WorkspaceTurn:
    """Attach these Workspace images to the turn, unless they are exactly the images already in view."""
    if reuse and _held(images, _latest_view(history)):
        return WorkspaceTurn(images=images, note=f"Using Workspace {_label(images)} (already in view)")
    return WorkspaceTurn(images=images, attach=[img.part for img in images], note=f"Using Workspace {_label(images)}")


def _label(images: list[StoredImage]) -> str:
    return f"image {_names(images)}" if len(images) == 1 else f"images {_names(images)}"


def clarify(request: str, candidates: list[StoredImage], want: int, *, total: int, max_images: int) -> WorkspaceTurn:
    """Ask which image(s) the user means instead of guessing."""
    which = "image" if want == 1 else ("images" if want == ALL else f"{_how_many(want)} images")
    if want != ALL and want > max_images:
        question = f"I can look at up to {_how_many(max_images)} images at once, Sir. Which ones would you like me to use?"
    else:
        question = f"Which {which} would you like me to use, Sir?"
    if len(candidates) == total:
        listing = f"Your Workspace has {_how_many(total)} {'image' if total == 1 else 'images'}: {_names(candidates)}."
    else:
        listing = f"{_how_many(len(candidates)).capitalize()} of your Workspace images match: {_names(candidates)}."
    hint = "You can say its name, say first, second or latest, or select it in the Workspace."
    return WorkspaceTurn(
        reply=f"{question} {listing} {hint}",
        stage=CHOICE_STAGE,
        note=f"Asked which Workspace image to use ({len(candidates)} candidates)",
        choice=WorkspaceChoice(request=request, candidates=[img.id for img in candidates], want=want),
    )


def _fits(images: list[StoredImage], want: int) -> bool:
    return bool(images) and (want == ALL or len(images) == want)


def _pick(
    words: list[str],
    pool: list[StoredImage],
    history: list[Message],
    *,
    want: int,
    choosing: bool,
) -> tuple[list[StoredImage] | None, list[StoredImage]]:
    """(the images meant, or None if unclear; the candidates to ask about when unclear)."""
    said = set(words)
    names, decisive = _name_matches(words, pool)
    if names:
        if _fits(names, want) or (choosing and decisive):
            return names, names
        if len(names) < want:
            # "compare the router screenshot with the other one"
            return (pool, pool) if want == 2 and len(pool) == 2 else (None, pool)
        pool = names  # several names match: narrow down by position, selection or recency below

    ordinal = _ordinal(words, choosing=choosing)
    if ordinal is not None:
        size = 1 if want == ALL else want
        picked = pool[-size:] if ordinal == -1 else pool[ordinal : ordinal + size]
        return (picked, pool) if len(picked) == size else (None, pool)

    if choosing:
        count = _count(words, choosing=True)
        if count == ALL or count == len(pool):
            return pool, pool

    selected = sorted((img for img in pool if img.selected), key=lambda img: img.selected_seq or 0)
    if selected and (said & _SELECTED_WORDS or (choosing and said & (_DEICTIC_WORDS | {"one"}))):
        if _fits(selected, want) or choosing:
            return selected, selected
        return None, selected if len(selected) > want else pool
    if want != ALL and len(selected) == want:
        return selected, selected

    if want == ALL or len(pool) == want:
        return pool, pool

    recent = _recent_workspace(history, pool)
    if said & _OTHER_WORDS and len(pool) == 2 and len(recent) == 1:
        return [img for img in pool if img is not recent[0]], pool
    # "that image", or "the image I uploaded" once every Workspace image has been discussed: the most recent one.
    all_seen = _held(pool, _in_view(history))
    if want == 1 and len(recent) == 1 and (said & _DEICTIC_WORDS or (said & _UPLOAD_WORDS and all_seen)):
        return recent, pool
    return None, pool


def plan_workspace_turn(
    state: "ConversationState",
    text: str,
    workspace: list[StoredImage],
    *,
    explicit: list[StoredImage] | None = None,
    attached: bool = False,
    max_images: int = 4,
    retention_minutes: int = 30,
) -> WorkspaceTurn:
    """
    Decide what the Workspace contributes to this turn. `workspace` is oldest upload first; `attached` means
    the message already carries images from the composer. Consumes `state.image_choice` (an earlier
    clarification); the caller stores `turn.choice` back when ALFRED asks again.
    """
    choice, state.image_choice = state.image_choice, None
    history = state.history()
    if explicit:
        return use_images(explicit, history, reuse=bool(text.strip()))
    if attached or not text.strip():
        return WorkspaceTurn()
    if state.pending is not None and (interpret_reply(text) != Verdict.UNCLEAR or is_short_reply(text)):
        return WorkspaceTurn()  # an answer to "Shall I go ahead?" never pulls in images
    words = _words(text)
    said = set(words)

    if choice is not None:
        candidates = [img for img in workspace if img.id in choice.candidates]
        if candidates:
            picked, _ = _pick(words, candidates, history, want=choice.want, choosing=True)
            if picked:
                turn = _limit(use_images(picked, history, reuse=False), choice.request, picked, len(workspace), max_images)
                turn.message = f"{choice.request} ({text.strip()})"
                return turn

    visual = bool(said & _VISUAL)
    in_view = _in_view(history)
    if not workspace:
        if visual and said & ({"workspace"} | _UPLOAD_WORDS | _SELECTED_WORDS) and not in_view:
            return WorkspaceTurn(
                reply=(
                    "There are no images in your Workspace at the moment, Sir. Workspace images are kept for "
                    f"{retention_minutes} minutes after they are uploaded; please add the image again in the Workspace."
                ),
                note="No Workspace image available",
            )
        return WorkspaceTurn()

    names, _ = _name_matches(words, workspace)
    if said & _DOCUMENT_WORDS and not visual and not names:
        return WorkspaceTurn()  # documents have their own path (file_search)
    selected = [img for img in workspace if img.selected]
    # A file name alone is not enough ("schedule a meeting" vs meeting-notes.png): it needs an image or Workspace cue.
    named = names and said & (_UPLOAD_WORDS | _COMPARE_WORDS | _DEICTIC_WORDS)
    triggered = visual or named or "workspace" in said or said & _SELECTED_WORDS or (selected and said & _DEICTIC_WORDS)
    if not triggered:
        return WorkspaceTurn()

    viewed = [img for img in workspace if any(img.part is part for part in in_view)]
    count = _count(words)
    compare = bool(said & _COMPARE_WORDS)
    specific = (
        names
        or "workspace" in said
        or said & _SELECTED_WORDS
        or _ordinal(words) is not None
        or count is not None
        or compare
        or (selected and not _held(selected, in_view))
        or (said & _UPLOAD_WORDS and (len(workspace) > 1 or any(img not in viewed for img in workspace)))
    )
    if in_view and not specific:
        return WorkspaceTurn()  # a follow-up about images already in this conversation

    want = count if count is not None else (ALL if said & _VISUAL_PLURAL and not compare else (2 if compare else 1))
    picked, candidates = _pick(words, workspace, history, want=want, choosing=False)
    if picked is None:
        if said & _SELECTED_WORDS and not selected:
            turn = clarify(text.strip(), workspace, want, total=len(workspace), max_images=max_images)
            turn.reply = f"No image is selected in your Workspace, Sir. {turn.reply}"
            return turn
        return clarify(text.strip(), candidates, want, total=len(workspace), max_images=max_images)
    return _limit(use_images(picked, history), text.strip(), picked, len(workspace), max_images)


def _limit(turn: WorkspaceTurn, request: str, picked: list[StoredImage], total: int, max_images: int) -> WorkspaceTurn:
    """A single message carries at most `max_images` images (MAX_IMAGES_PER_MESSAGE)."""
    if len(picked) <= max_images:
        return turn
    return clarify(request, picked, len(picked), total=total, max_images=max_images)
