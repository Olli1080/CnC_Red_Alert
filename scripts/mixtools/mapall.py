#!/usr/bin/env python3
"""Decrypt the index of every MIX in the CD1 folder and list its entries."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

BASE = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
FILES = ["MAIN.MIX", "REDALERT.MIX", "EXPAND.MIX", "EXPAND2.MIX", "HIRES1.MIX", "LORES1.MIX"]
n, _ = M.embedded_modulus()

def parse_mix(path, verbose=True):
    raw = open(path, "rb").read()
    first, second = struct.unpack("<HH", raw[0:4])
    enc = bool(second & 2)
    digest = bool(second & 1)
    if first != 0:
        print("%s: NOT extended format (First=%d)" % (os.path.basename(path), first))
        return
    pos = 4
    if enc:
        keyblock = raw[pos:pos+80]; pos += 80
        padded = M.rsa_unwrap(keyblock, n)
        bf = M.Blowfish(padded[:56])
    else:
        bf = None
    if digest:
        pos += 20  # SHA digest sits before the header? (per Cache(): digest first)
    if bf:
        hdr = bf.decrypt(raw[pos:pos+8])[:6]
    else:
        hdr = raw[pos:pos+6]
    count, datasize = struct.unpack("<hi", hdr)
    print("\n=== %s  size=%d  First=%d Second=0x%02x enc=%s digest=%s" %
          (os.path.basename(path), len(raw), first, second, enc, digest))
    if not (0 < count < 1000000):
        print("  BAD FileHeader count=%d datasize=%d" % (count, datasize))
        return
    index_len = 6 + count * 12
    blocks = math.ceil(index_len / 8)
    if bf:
        stream = bf.decrypt(raw[pos:pos+blocks*8])
    else:
        stream = raw[pos:pos+index_len]
    datastart = pos + blocks * 8
    print("  count=%d datasize=%d datastart=%d (filesize-datastart=%d)" %
          (count, datasize, datastart, len(raw) - datastart))
    tot = 0
    for i in range(count):
        crc, off, size = struct.unpack("<iii", stream[6+i*12:6+i*12+12])
        tot += size
        if i < 40:
            head = raw[datastart+off:datastart+off+16]
            print("  [%3d] crc=%08x off=%10d size=%10d head=%s" %
                  (i, crc & 0xFFFFFFFF, off, size, head.hex()))
    if count > 40:
        print("  ... (%d more entries)" % (count - 40))
    print("  sum(size)=%d" % tot)

for f in FILES:
    parse_mix(os.path.join(BASE, f))