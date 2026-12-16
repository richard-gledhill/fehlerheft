"""Scriptable stand-ins for the model seams, shared by tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fehlerheft.models import ChatMessage, ModelError


@dataclass
class ChatCall:
    """One recorded call to :meth:`FakeChatModel.chat`."""

    messages: list[ChatMessage]
    model: str
    schema: dict[str, Any] | None
    keep_alive: str | int | None


@dataclass
class FakeChatModel:
    """A :class:`~fehlerheft.models.ChatModel` that returns queued replies and records what it was sent.

    A queued ``str`` is returned; a queued ``Exception`` is raised.
    """

    replies: list[str | Exception] = field(default_factory=list)
    calls: list[ChatCall] = field(default_factory=list)
    unloaded: list[str] = field(default_factory=list)

    def queue(self, *replies: str | Exception) -> None:
        """Append replies to return, in order, on later calls."""
        self.replies.extend(replies)

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        schema: dict[str, Any] | None = None,
        keep_alive: str | int | None = None,
    ) -> str:
        """Record the call and return or raise the next queued reply."""
        self.calls.append(ChatCall(list(messages), model, schema, keep_alive))
        if not self.replies:
            msg = "FakeChatModel has no queued reply."
            raise ModelError(msg)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def unload(self, model: str) -> None:
        """Record the unload."""
        self.unloaded.append(model)
