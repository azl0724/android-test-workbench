"""Bounded decoder for noninterlaced 8-bit RGB/RGBA PNG evidence.

Conservative subset: no palettes, animation, ancillary payloads or trailing
bytes. Fully inflate and unfilter every row; store the original bytes only.
"""
import struct
import zlib


def valid_png(data):
    def check(condition):
        if not condition:
            raise ValueError("invalid_page_png")

    check(type(data) is bytes and len(data) <= 16*1024*1024
          and data.startswith(b"\x89PNG\r\n\x1a\n"))
    pos, shape, parts, ended = 8, None, [], False
    while pos < len(data):
        check(pos+12 <= len(data))
        size, tag = struct.unpack_from(">I4s", data, pos)
        end = pos+8+size
        check(end+4 <= len(data))
        check(zlib.crc32(data[pos+4:end]) == struct.unpack_from(">I",data,end)[0])
        block = data[pos+8:end]
        if tag == b"IHDR":
            check(pos == 8 and size == 13)
            w,h,depth,color,c,f,i = struct.unpack(">IIBBBBB",block)
            check(w and h and w*h <= 8_000_000 and depth == 8 and color in (2,6)
                  and c == f == i == 0)
            shape = w,h,3 if color == 2 else 4
        elif tag == b"IDAT":
            check(shape and len(parts)<4096)
            parts.append(block)
        elif tag == b"IEND":
            check(parts and not size and end+4 == len(data))
            ended = True
        else:
            raise ValueError("unsupported_page_png_chunk")
        pos = end+4
    check(ended and shape)
    w,h,bpp = shape
    stride = w*bpp
    size = (stride+1)*h
    decoder = zlib.decompressobj()
    raw = decoder.decompress(b"".join(parts),size+1)
    check(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail and len(raw)==size)
    prev = bytearray(stride)
    for pos in range(0,size,stride+1):
        filt = raw[pos]
        check(filt <= 4)
        row = bytearray(raw[pos+1:pos+stride+1])
        if filt:
            for j,value in enumerate(row):
                a = row[j-bpp] if j>=bpp else 0
                b = prev[j]
                c = prev[j-bpp] if j>=bpp else 0
                if filt==1: x=a
                elif filt==2: x=b
                elif filt==3: x=(a+b)//2
                else:
                    p=a+b-c
                    da,db,dc=abs(p-a),abs(p-b),abs(p-c)
                    x=a if da<=db and da<=dc else b if db<=dc else c
                row[j]=(value+x)&255
        prev=row
    return data
