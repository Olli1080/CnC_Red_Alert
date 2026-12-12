#!/usr/bin/env python3
"""Parse the nested SNOW.MIX inside MAIN.MIX; verify M2's new shape files exist."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

MIX = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\MAIN.MIX"
raw = open(MIX, "rb").read()
n, _ = M.embedded_modulus()

def unwrap(blob):
    keyblock = blob[4:84]
    padded = M.rsa_unwrap(keyblock, n)
    return M.Blowfish(padded[:56])

def parse_index(blob, pos):
    bf = unwrap(blob)
    count, datasize = struct.unpack("<hi", bf.decrypt(blob[pos:pos+8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(blob[pos:pos+blocks*8])
    datastart = pos + blocks * 8
    ents = [struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count)]
    return [(c & 0xFFFFFFFF, o, s) for (c, o, s) in ents], datasize, datastart

# outer
bf = unwrap(raw)
count, datasize = struct.unpack("<hi", bf.decrypt(raw[84:92])[:6])
il = 6 + count * 12
blocks = math.ceil(il / 8)
stream = bf.decrypt(raw[84:84+blocks*8])
ods = 84 + blocks * 8
outer = [struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count)]
outer = [(c & 0xFFFFFFFF, o, s) for (c, o, s) in outer]

# find SNOW.MIX
snow_crc = M.calc_crc(b"SNOW.MIX")
c, o, s = next(e for e in outer if e[0] == snow_crc)
nest = raw[ods+o : ods+o+s]
print("SNOW.MIX nested: off=%d size=%d" % (o, s))
entries, ndatasize, nds = parse_index(nest, 84)
print("nested: count=%d datasize=%d datastart=%d" % (len(entries), ndatasize, nds))
crcset = {e[0]: e for e in entries}

# candidate names for M2's new/needed shapes
cands = []
for base in ["MEDI", "TRUK", "MCV", "JEEP", "HARV", "DOG", "E1", "E2", "C7", "C8",
             "V19", "WEAP", "FACT", "PROC", "POWR", "BARR", "KENN", "BRL3", "BARL", "SILO"]:
    for ext in [".SHP", ".SNO"]:
        cands.append(base + ext)
for i in list(range(0, 18)) + list(range(1, 6)):
    nm = "T%02d" % i if i < 18 else "TC%02d" % i
for i in range(1, 18):
    for ext in [".SHP", ".SNO"]:
        cands.append("T%02d%s" % (i, ext))
for i in range(1, 6):
    for ext in [".SHP", ".SNO"]:
        cands.append("TC%02d%s" % (i, ext))
for pal in ["SNOW.PAL", "TEMPERAT.PAL", "TRANSLUC.SHP", "CREDIT.SHP", "CREDITB.SHP",
            "MOUSE.SHP", "ROTK.SHP"]:
    cands.append(pal)

found, missing = [], []
for nm in cands:
    c = M.calc_crc(nm.upper().encode())
    if c in crcset:
        cc, oo, ss = crcset[c]
        head = nest[nds+oo:nds+oo+8]
        found.append((nm, ss, head))
    else:
        missing.append(nm)
print("\nFOUND in SNOW.MIX (%d):" % len(found))
for nm, ss, head in found:
    print("  %-14s size=%8d head=%r" % (nm, ss, head))
print("\nMISSING (%d): %s" % (len(missing), " ".join(missing)))