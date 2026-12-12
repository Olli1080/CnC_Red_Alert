#!/usr/bin/env python3
"""Extract scenario INIs from the nested GENERAL.MIX inside MAIN.MIX."""
import os, sys, struct, math, string
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

MIX = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\MAIN.MIX"
OUT = os.path.dirname(os.path.abspath(__file__))
raw = open(MIX, "rb").read()
n, _ = M.embedded_modulus()

# ---- outer index: find sub[11] = GENERAL.MIX ----
def outer_entries(raw):
    bf, pos = unwrap(raw)
    count, datasize = struct.unpack("<hi", bf.decrypt(raw[pos:pos+8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(raw[pos:pos+blocks*8])
    datastart = pos + blocks * 8
    ents = [struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count)]
    return ents, datastart

def unwrap(raw):
    keyblock = raw[4:84]
    padded = M.rsa_unwrap(keyblock, n)
    return M.Blowfish(padded[:56]), 84

ents, ods = outer_entries(raw)
# GENERAL.MIX crc
gen_crc = M.calc_crc(b"GENERAL.MIX")
gc, goff, gsize = next(e for e in ents if (e[0] & 0xFFFFFFFF) == gen_crc)
nest = raw[ods+goff : ods+goff+gsize]
print("GENERAL.MIX nested blob: off=%d size=%d" % (goff, gsize))

# ---- nested index ----
nbf, npos = unwrap(nest)
count, datasize = struct.unpack("<hi", nbf.decrypt(nest[npos:npos+8])[:6])
il = 6 + count * 12
blocks = math.ceil(il / 8)
stream = nbf.decrypt(nest[npos:npos+blocks*8])
nds = npos + blocks * 8
entries = [struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count)]
print("nested: count=%d datasize=%d datastart=%d" % (count, datasize, nds))

# ---- brute-force names ----
def crc(b): return M.calc_crc(b)
crcset = {e[0] & 0xFFFFFFFF for e in entries}
found = {}   # crc -> name
players = string.ascii_uppercase
dirs = string.ascii_uppercase
vars_ = string.ascii_uppercase
for p in players:
    for num in range(1, 100):
        for d in dirs:
            for v in vars_:
                nm = "SC%s%02d%s%s.INI" % (p, num, d, v)
                c = crc(nm.encode())
                if c in crcset:
                    found[c] = nm

named = 0
for i, (c, o, s) in enumerate(entries):
    c &= 0xFFFFFFFF
    nm = found.get(c)
    if nm:
        named += 1
    head = nest[nds+o:nds+o+12]
    if i < 130:
        print("[%3d] crc=%08x off=%9d size=%8d %-14s %r" % (i, c, o, s, nm or "?", head))
print("named %d / %d entries" % (named, count))

# ---- extract SCG01EA.INI and SCG02EA.INI ----
for target in ("SCG01EA.INI", "SCG02EA.INI"):
    c = crc(target.encode())
    hit = next(((i, e) for i, e in enumerate(entries) if (e[0] & 0xFFFFFFFF) == c), None)
    if not hit:
        print("%s NOT FOUND" % target)
        continue
    i, (cc, o, s) = hit
    blob = nest[nds+o : nds+o+s]
    fn = os.path.join(OUT, target.lower().replace(".ini", "_extracted.ini"))
    open(fn, "wb").write(blob)
    print("\n=== %s -> nsub[%d] size=%d, saved to %s ===" % (target, i, s, fn))
    print(blob.decode("latin1"))