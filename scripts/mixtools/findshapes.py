#!/usr/bin/env python3
"""Find which nested MIX holds MEDI.SHP / TRUK.SHP / MCV.SHP / JEEP.SHP / SNOW.PAL."""
import os, sys, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

CD1 = r"C:\Program Files (x86)\Steam\steamapps\common\CnCRemastered\Data\CNCDATA\RED_ALERT\CD1"
n, _ = M.embedded_modulus()

def unwrap(blob):
    padded = M.rsa_unwrap(blob[4:84], n)
    return M.Blowfish(padded[:56])

def parse_index(blob, pos=84):
    bf = unwrap(blob)
    count, datasize = struct.unpack("<hi", bf.decrypt(blob[pos:pos+8])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(blob[pos:pos+blocks*8])
    return [(c & 0xFFFFFFFF, o, s) for c, o, s in
            (struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count))], datasize, pos + blocks * 8

def outer_entries(raw):
    bf = unwrap(raw)
    count, datasize = struct.unpack("<hi", bf.decrypt(raw[84:92])[:6])
    il = 6 + count * 12
    blocks = math.ceil(il / 8)
    stream = bf.decrypt(raw[84:84+blocks*8])
    ods = 84 + blocks * 8
    return [(c & 0xFFFFFFFF, o, s) for c, o, s in
            (struct.unpack("<iii", stream[6+i*12:6+i*12+12]) for i in range(count))], ods

targets = {M.calc_crc(nm.encode()): nm for nm in
           ["MEDI.SHP","TRUK.SHP","MCV.SHP","JEEP.SHP","HARV.SHP","DOG.SHP","E1.SHP","E2.SHP",
            "SNOW.PAL","TEMPERAT.PAL","INTERIOR.PAL","CREDIT.SHP","CREDITB.SHP","MOUSE.SHP",
            "TRANSLUC.SHP","ROTK.SHP","V19.SHP","WEAP.SHP","BRL3.SHP","BARL.SHP","KENN.SHP",
            "SILO.SHP","FACT.SHP","PROC.SHP","POWR.SHP","BARR.SHP"]}

for mixname in ["MAIN.MIX", "REDALERT.MIX"]:
    raw = open(os.path.join(CD1, mixname), "rb").read()
    ents, ods = outer_entries(raw)
    print("\n=== %s: %d outer entries ===" % (mixname, len(ents)))
    for i, (c, o, s) in enumerate(ents):
        # name this outer entry if it matches a known logical name
        blob = raw[ods+o : ods+o+s]
        try:
            nested, nds_size, nds = parse_index(blob)
        except Exception as e:
            print("[%2d] crc=%08x size=%9d UNPARSEABLE (%s)" % (i, c, s, e))
            continue
        hits = [targets[e[0]] for e in nested if e[0] in targets]
        print("[%2d] crc=%08x size=%9d nested_count=%3d datasize=%9d hits: %s" %
              (i, c, s, len(nested), nds_size, " ".join(hits) if hits else "-"))