#!/usr/bin/env python3
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

mix = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\MAIN.MIX"
raw = open(mix, "rb").read()
n, _ = M.embedded_modulus()

# outer index -> sub[11]
sb11_start = 236 + 2239612
sb11 = raw[sb11_start : sb11_start + 14932344]
keyblock = sb11[4:84]
padded = M.rsa_unwrap(keyblock, n)
bf = M.Blowfish(padded[:56])
hdr = bf.decrypt(sb11[84:92])
count, datasize = struct.unpack("<hi", hdr[0:6])
index_len = 6 + count * 12
blocks = math.ceil(index_len / 8)
stream = bf.decrypt(sb11[84 : 84 + blocks * 8])
nds = 84 + blocks * 8
entries = []
for i in range(count):
    crc, off, size = struct.unpack("<iii", stream[6 + i * 12 : 6 + i * 12 + 12])
    entries.append((crc & 0xFFFFFFFF, off, size))

# 1) dump nsub[1] fully-ish
crc, off, size = entries[1]
blob = sb11[nds + off : nds + off + size]
print("nsub[1] size=%d" % size)
print(blob[:400].decode("latin1"))
print("...")
print("contains SCG02EA?", b"SCG02EA" in blob)
print("contains SCG01EA?", b"SCG01EA" in blob)

# 2) CRC-match candidate scenario names against nested index
#    SC%c%02d%c%c.INI : side in {A,G}, num 01..12, theater pairs
theaters = ["EA", "EN", "SA", "SN", "IA", "IN", "UA", "UN"]
cands = []
for side in "AG":
    for num in range(1, 13):
        for th in theaters:
            cands.append("SC%s%02d%s.INI" % (side, num, th))

bycrc = {e[0]: (i, e) for i, e in enumerate(entries)}
found = 0
for nm in cands:
    c = M.calc_crc(nm.upper().encode())
    if c in bycrc:
        i, e = bycrc[c]
        head = sb11[nds + e[1] : nds + e[1] + 24]
        print("MATCH %-14s crc=%08x nsub[%d] off=%d size=%d head=%r" % (nm, c, i, e[1], e[2], head))
        found += 1
print("matched %d/%d candidates" % (found, len(cands)))

# 3) how many nested entries start with '[' (text files)?
txt = 0
for i, (c, o, s) in enumerate(entries):
    if sb11[nds + o : nds + o + 1] == b"[":
        txt += 1
print("nested entries starting with '[': %d / %d" % (txt, count))