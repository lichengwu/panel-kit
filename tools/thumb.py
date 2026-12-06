#!/usr/bin/env python3
"""Thumbnail generator, standard library only.

Why not sips: it writes an EXIF block into the output. Images that ship in
the repo should carry no metadata at all (author, software, timestamps).

Usage: python3 tools/thumb.py <in.png> <out.png> [height]
       (height defaults to 300; width follows the aspect ratio)
"""
import struct
import sys
import zlib


def read_png(path):
    b = open(path, "rb").read()
    assert b[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG: %s" % path
    i, idat = 8, b""
    w = h = bd = ct = il = None
    while i < len(b) - 8:
        ln = struct.unpack(">I", b[i:i + 4])[0]
        typ, data = b[i + 4:i + 8], b[i + 8:i + 8 + ln]
        if typ == b"IHDR":
            w, h, bd, ct, _, _, il = struct.unpack(">IIBBBBB", data)
        elif typ == b"IDAT":
            idat += data
        i += 12 + ln
    assert bd == 8 and il == 0, "only 8-bit non-interlaced PNG is supported"
    ch = {2: 3, 6: 4, 3: 1, 0: 1, 4: 2}[ct]
    raw = zlib.decompress(idat)
    bpp, stride = ch, w * ch
    out = bytearray(h * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(h):
        f = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif f == 3:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((a + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                bb = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + bb - c
                pa, pb, pc = abs(p - a), abs(p - bb), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (bb if pb <= pc else c)
                line[x] = (line[x] + pr) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, ch, bytes(out)


def write_png(path, w, h, buf):
    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff))
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw += buf[y * stride:(y + 1) * stride]
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    open(path, "wb").write(png)


def make_thumb(src, dst, height=300):
    w, h, ch, buf = read_png(src)
    # normalise to RGBA
    if ch == 3:
        rgba = bytes(b"".join(bytes((buf[i], buf[i + 1], buf[i + 2], 255))
                              for i in range(0, len(buf), 3)))
    elif ch == 1:
        rgba = bytes(b"".join(bytes((v, v, v, 255)) for v in buf))
    else:
        rgba = buf
    th = int(height)
    tw = max(1, round(w * th / h))
    out = bytearray(tw * th * 4)
    for y in range(th):
        sy = min(h - 1, y * h // th)
        row = sy * w
        for x in range(tw):
            sx = min(w - 1, x * w // tw)
            si = (row + sx) * 4
            di = (y * tw + x) * 4
            out[di:di + 4] = rgba[si:si + 4]
    write_png(dst, tw, th, bytes(out))
    return tw, th


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    hgt = int(sys.argv[3]) if len(sys.argv) > 3 else 300
    print("%sx%s" % make_thumb(sys.argv[1], sys.argv[2], hgt))
