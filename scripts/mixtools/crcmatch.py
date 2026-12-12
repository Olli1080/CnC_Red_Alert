#!/usr/bin/env python3
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mixdump as M

outer_main = [0x82142d0c,0xa2361104,0xaa422128,0xbf8e2fd8,0xd3b23c1e,0xe39a0c20,
              0xead9d5b8,0xf6e1d5b8,0x06e7e9d4,0x123918f7,0x42010709,0x7229e10e]
outer_ra   = [0x821fe12a,0x97a79a21,0xa7e3821f,0xa7e39a2f,0xaf722a1c,0xeb820dfc]

names = [
 "MAIN.MIX","REDALERT.MIX","EXPAND.MIX","EXPAND2.MIX","HIRES1.MIX","LORES1.MIX",
 "CONQUER.MIX","SNOW.MIX","TEMPERAT.MIX","INTERIOR.MIX","GENERAL.MIX","SCORES.MIX",
 "MOVIES1.MIX","MOVIES2.MIX","EDHI.MIX","EDLO.MIX","SOUNDS.MIX","RUSSIAN.MIX",
 "ALLIES.MIX","SPEECH.MIX","TRANSIT.MIX","LOCAL.MIX","HIRES.MIX","LORES.MIX",
 "NCHIRES.MIX","WOLAPI.MIX",
 "TEMPERAT.PAL","SNOW.PAL","INTERIOR.PAL",
 "SCG01EA.INI","SCG02EA.INI","SCG03EA.INI","SCA01EN.INI",
 "temperat.pal","snow.pal",
]
for nm in names:
    c = M.calc_crc(nm.upper().encode())
    tag = []
    if c in outer_main: tag.append("MAIN[%d]" % outer_main.index(c))
    if c in outer_ra:   tag.append("RA[%d]" % outer_ra.index(c))
    print("%-16s crc=%08x %s" % (nm, c, " ".join(tag) if tag else ""))