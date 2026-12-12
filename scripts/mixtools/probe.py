#!/usr/bin/env python3
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

mix = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1\MAIN.MIX"
raw = open(mix,"rb").read()
n, _ = M.embedded_modulus()

def dump(label, start, length, buf):
    print("\n=== %s @ %d ===" % (label, start))
    chunk = buf[start:start+length]
    for i in range(0, len(chunk), 16):
        row = chunk[i:i+16]
        print("%08x  %-47s  |%s|" % (start+i, " ".join("%02x"%b for b in row),
              "".join(chr(b) if 32<=b<127 else "." for b in row)))

# --- first INI context ---
ini=[]
i=raw.find(b"[Basic]")
while i!=-1:
    ini.append(i); i=raw.find(b"[Basic]",i+1)
print("total [Basic]:", len(ini))
dump("first INI context", ini[0]-32, 160, raw)

# --- sub[11] ---
sb11_start = 236 + 2239612
sb11 = raw[sb11_start : sb11_start + 14932344]
print("\nsub[11] len =", len(sb11))
first, second = struct.unpack("<HH", sb11[0:4])
print("sub[11] alternate: First=%d Second=0x%02x (enc=%s)" % (first, second, bool(second&2)))
dump("sub[11] start", 0, 96, sb11)

if first == 0 and (second & 2):
    keyblock = sb11[4:84]
    padded = M.rsa_unwrap(keyblock, n)
    print("nested rsa first56:", padded[:56].hex())
    bf = M.Blowfish(padded[:56])
    hdr = bf.decrypt(sb11[84:92])
    count, datasize = struct.unpack("<hi", hdr[0:6])
    print("nested FileHeader: count=%d datasize=%d  first8=%s" % (count, datasize, hdr.hex()))
    if 0 < count < 100000:
        index_len = 6 + count*12
        blocks = math.ceil(index_len/8)
        stream = bf.decrypt(sb11[84 : 84+blocks*8])
        nds = 84 + blocks*8
        print("nested datastart=%d" % nds)
        for i in range(count):
            crc, off, size = struct.unpack("<iii", stream[6+i*12:6+i*12+12])
            head = sb11[nds+off : nds+off+20]
            print("  nsub[%3d] crc=%08x off=%9d size=%9d head=%r" % (i, crc&0xFFFFFFFF, off, size, head))