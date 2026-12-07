from __future__ import annotations

from collections import OrderedDict
from typing import Any

from PIL import Image, ImageDraw

BitmapResult = tuple[int, int, Image.Image]
BitmapKey = tuple[str, tuple[str, str], int | None]


class BitmapTextCache:
    """Bounded least-recently-used cache of rendered text bitmaps."""

    def __init__(self, max_entries: int = 512, max_bytes: int = 2 * 1024 * 1024) -> None:
        """Create a bitmap cache.

        Args:
            max_entries: Maximum rendered strings retained in memory.

        Raises:
            ValueError: If ``max_entries`` is not positive.
        """
        if max_entries <= 0:
            raise ValueError("max_entries must be greater than zero")
        if max_bytes <= 0:
            raise ValueError("max_bytes must be greater than zero")
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._bytes = 0
        self._entries: OrderedDict[BitmapKey, BitmapResult] = OrderedDict()

    def get(self, text: str, font: Any) -> BitmapResult:
        """Return a cached or newly rendered monochrome text bitmap."""
        key = (text, font.getname(), getattr(font, "size", None))
        cached = self._entries.get(key)
        if cached is not None:
            self._entries.move_to_end(key)
            return cached

        left, top, right, bottom = font.getbbox(text)
        # Preserve the original baseline/positive margins while making room
        # for glyphs that extend left or above their anchor.
        left, top = min(0, left), min(0, top)
        text_width, text_height = max(1, right - left), max(1, bottom - top)
        bitmap = Image.new("L", [text_width, text_height], color=0)
        ImageDraw.Draw(bitmap).text((-left, -top), text=text, font=font, fill=255)
        result = (text_width, text_height, bitmap)
        size = text_width * text_height
        if size > self._max_bytes:
            return result
        self._entries[key] = result
        self._bytes += size
        while len(self._entries) > self._max_entries or self._bytes > self._max_bytes:
            _, (width, height, _) = self._entries.popitem(last=False)
            self._bytes -= width * height
        return result

    @property
    def bytes_used(self) -> int:
        return self._bytes

    def __len__(self) -> int:
        """Return the number of cached bitmap entries."""
        return len(self._entries)
