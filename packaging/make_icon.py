"""Draw the app icon (256x256 PNG) without image libraries: a screen with a subtitle bar.

    uv run python packaging/make_icon.py   -> shell/buildres/icon.png
"""

import struct
import zlib
from pathlib import Path

import numpy as np

N = 256


def rounded_rect(img, x0, y0, x1, y1, r, color):
    yy, xx = np.mgrid[0:N, 0:N]
    inside = (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)
    for cx, cy in ((x0 + r, y0 + r), (x1 - r - 1, y0 + r), (x0 + r, y1 - r - 1), (x1 - r - 1, y1 - r - 1)):
        corner = ((xx < x0 + r) | (xx >= x1 - r)) & ((yy < y0 + r) | (yy >= y1 - r))
        near = (np.abs(xx - cx) <= r) & (np.abs(yy - cy) <= r)
        inside &= ~(corner & near & ((xx - cx) ** 2 + (yy - cy) ** 2 > r * r))
    img[inside] = color


def main() -> None:
    img = np.zeros((N, N, 4), dtype=np.uint8)
    rounded_rect(img, 8, 8, 248, 248, 48, (37, 99, 235, 255))  # blue tile
    rounded_rect(img, 40, 52, 216, 168, 14, (15, 23, 42, 255))  # dark screen
    rounded_rect(img, 58, 128, 198, 150, 8, (255, 255, 255, 255))  # subtitle bar
    rounded_rect(img, 84, 100, 172, 116, 6, (148, 163, 184, 255))  # previous line
    rounded_rect(img, 104, 184, 152, 200, 6, (255, 255, 255, 230))  # stand
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(N))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    out = Path(__file__).resolve().parent.parent / "shell" / "buildres" / "icon.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png)
    print(out)


if __name__ == "__main__":
    main()
