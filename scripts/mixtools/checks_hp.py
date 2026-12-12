#!/usr/bin/env python3
"""Extract MEDI.SHP + E1.SHP from nested HIRES.MIX; compare structure/compression."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

CD1 = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
n, _ = M.embedded_modulus()

def unwrap(blob):
    return M.Blowfish(M.rsa_unwrap(blob[4:84], n)[:56])

def parse_index(blob, pos=84):
    bf = unwrap(blob)
    count, datasize = struct.unpack("<hi", bf.decrypt(blob[pos:pos+8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(blob[pos:pos+blocks*8])
    ents = [(c & 0xFFFFFFFF, o, s) for c, o, s in
            (struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count))]
    return ents, pos + blocks * 8

def is_mix(blob):
    return len(blob) > 88 and blob[0:2] == b"\x00\x00" and (blob[2] & 0x02)

want = {M.calc_crc(nm.encode()): nm for nm in ["MEDI.SHP", "E1.SHP", "E2.SHP", "JEEP.SHP"]}
found = {}
for mixname in ["REDALERT.MIX", "MAIN.MIX"]:
    raw = open(os.path.join(CD1, mixname), "rb").read()
    try:
        ents, ods = parse_index(raw)
    except Exception:
        continue
    for i, (c, o, s) in enumerate(ents):
        blob = raw[ods+o : ods+o+s]
        if not is_mix(blob):
            continue
        try:
            nents, nds = parse_index(blob)
        except Exception:
            continue
        for j, (nc, no, ns) in enumerate(nents):
            if nc in want and want[nc] not in found:
                found[want[nc]] = blob[nds+no : nds+no+ns]
    if len(found) == len(want):
        break

for nm in ["E1.SHP", "E2.SHP", "JEEP.SHP", "MEDI.SHP"]:
    d = found.get(nm)
    if d is None:
        print("%-10s NOT FOUND" % nm); continue
    # C&C .SHP on-disk: first 2 bytes = number of frames (cframes);
    # then cframes * 2-byte frame offsets; frames follow.
    cframes = struct.unpack("<h", d[0:2])[0]
    print("%-10s size=%7d cframes=%4d  head=%s" % (nm, len(d), cframes, d[:8].hex()))
    # sanity: offsets should be increasing and within file
    if 0 < cframes < 4096:
        offs = struct.unpack("<%dh" % cframes, d[2:2+2*cframes])
        print("           offsets[0..4]=%s last=%d (file=%d) monotonic=%s" %
              (list(offs[:5]), offs[-1], len(d), all(offs[i] <= offs[i+1] for i in range(len(offs)-1))))