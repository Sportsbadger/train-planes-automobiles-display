"""Opt-in batch conversion for the SSD1322 monochrome display."""

from luma.oled.device import ssd1322


def _pixel_pair_table(first_bit):
    high_pixel = 0x80 >> first_bit
    low_pixel = high_pixel >> 1
    return bytes(
        (0xF0 if source & high_pixel else 0) | (0x0F if source & low_pixel else 0)
        for source in range(256)
    )


# Each packed Pillow byte contains eight pixels. The SSD1322 uses four bytes
# for those pixels, with the left pixel of each pair in the high nibble.
_PIXEL_PAIR_TABLES = tuple(_pixel_pair_table(bit) for bit in (0, 2, 4, 6))


def pack_mono_pixels(image):
    """Expand a 1-bit crop with four-pixel-aligned width for SSD1322 RAM."""
    packed_bits = image.tobytes()
    expanded = bytearray(len(packed_bits) * 4)
    for offset, table in enumerate(_PIXEL_PAIR_TABLES):
        expanded[offset::4] = packed_bits.translate(table)

    row_bytes = image.width // 2
    padded_row_bytes = (image.width + 7) // 8 * 4
    if row_bytes == padded_row_bytes:
        return expanded

    # Luma aligns its update boxes to four pixels. A width of 4 mod 8 has
    # two extra expanded bytes at the end of every row, including the last.
    return b"".join(
        expanded[start:start + row_bytes]
        for start in range(0, len(expanded), padded_row_bytes)
    )


class FastSSD1322(ssd1322):
    """Preserve Luma's orientation, changed regions and SPI commands."""

    def display(self, image):
        if self.mode != "1":
            return super().display(image)

        assert image.mode == self.mode
        assert image.size == self.size

        image = self.preprocess(image)
        for _, bounding_box in self.framebuffer.redraw(image):
            left, top, right, bottom = self._inflate_bbox(bounding_box)
            crop = image.crop((left, top, right, bottom))
            self._set_position(top, right, bottom, left)
            self.data(list(pack_mono_pixels(crop)))
