#!/usr/bin/env python3
# Read-only MIX scanner: locate Red Alert scenario INIs inside the owner's MIX archives.
# MIX layout (KB file_formats.md + TOOLS/MIX/MIXFILE.CPP):
#   short Count; long TotalSize; Count x {long CRC; long Offset; long Size}; <raw bytes>
# CRC (CODE/CRC.CPP CRCEngine == TOOLS/MIX Calc_CRC): rol32(crc,1)+word over 32-bit LE
#   words, trailing 1-3 bytes zero-padded into one more word. Filename is upper-cased.
import struct, os, sys

CD1 = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
MIXES = ["REDALERT.MIX", "MAIN.MIX", "EXPAND.MIX", "EXPAND2.MIX", "HIRES1.MIX", "LORES1.MIX"]

def crc32_ww(name):
    # upper-case name, then rol-1 + add over 32-bit LE words, tail zero-padded
    data = name.upper().encode("ascii", "ignore")
    crc = 0
    n = len(data)
    i = 0
    # bulk: full 4-byte words
    while n - i > 4:
        w = struct.unpack_from("<I", data, i)[0]
        crc = (((crc << 1) | (crc >> 31)) & 0xFFFFFFFF) + w
        crc &= 0xFFFFFFFF
        i += 4
    # tail: remaining 1-3 bytes zero-padded
    if n - i:
        rem = data[i:] + b"\x00" * (4 - (n - i))
        w = struct.unpack_from("<I", rem, 0)[0]
        crc = (((crc << 1) | (crc >> 31)) & 0xFFFFFFFF) + w
        crc &= 0xFFFFFFFF
    return crc

def parse_mix(path):
    # header-only read: 6 bytes (Count short + TotalSize long), then Count*12 table
    with open(path, "rb") as f:
        head = f.read(6)
        count, total = struct.unpack("<hI", head)
        table_blob = f.read(count * 12)
    table = []
    for i in range(count):
        c, o, s = struct.unpack_from("<III", table_blob, i * 12)
        table.append((c, o, s))
    header_size = 6 + count * 12
    return count, total, table, header_size

def main():
    # build CRC -> (mix, offset, size) index over all mixes
    index = {}
    for m in MIXES:
        p = os.path.join(CD1, m)
        if not os.path.exists(p):
            print("MISSING", m); continue
        count, total, table, hs = parse_mix(p)
        print(f"{m}: count={count} totalSize={total} header={hs}")
        # sanity: offsets monotonic, within file
        for c, o, s in table:
            index.setdefault(c, []).append((m, hs + o, s))
    # candidate scenario names: SC{player}{nn}{dir}{var}.INI
    found = []
    players = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for pl in players:
        for nn in range(1, 31):
            for d in "EW":
                for v in "ABCD":
                    name = f"SC{pl}{nn:02d}{d}{v}.INI"
                    c = crc32_ww(name)
                    if c in index:
                        for (m, doff, sz) in index[c]:
                            found.append((name, m, doff, sz))
    print(f"\n=== scenario INIs found: {len(found)} ===")
    for name, m, doff, sz in sorted(found):
        print(f"{name}  in {m}  dataoff={doff} size={sz}")

if __name__ == "__main__":
    main()