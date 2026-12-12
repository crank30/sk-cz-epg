#!/usr/bin/env python3
"""Low-memory XMLTV merger for the SK/CZ EPG GitHub Pages project."""
import gzip
import shutil
import sqlite3
import time
import urllib.request
from pathlib import Path
import xml.etree.ElementTree as ET

SOURCES = [
    ("EPGshare ALL SOURCES1", "https://epgshare01.online/epgshare01/epg_ripper_ALL_SOURCES1.xml.gz"),
    ("Teleonline", "https://teleonline.github.io/epg/epg.xml.gz"),
    ("Open-EPG Slovakia", "https://www.open-epg.com/files/slovakia.xml.gz"),
    ("Open-EPG Czech", "https://www.open-epg.com/files/czech.xml.gz"),
    ("epg.today Central Europe", "https://epg.today/free/centraleurope.xml.gz"),
    ("Free-EPG Slovakia", "https://free-epg.de/api/epg/sk.xml.gz"),
]
WORK = Path(".work")
OUT = Path("public/epg.xml")

def tagname(tag):
    return tag.rsplit("}", 1)[-1]

def main():
    WORK.mkdir(exist_ok=True)
    OUT.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(WORK / "seen.sqlite")
    db.execute("DROP TABLE IF EXISTS seen")
    db.execute("CREATE TABLE seen (k TEXT PRIMARY KEY)")
    tmp = OUT.with_suffix(".xml.tmp")
    channels = programmes = 0
    source_report = []
    try:
        with tmp.open("wb") as out:
            out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="SK-CZ EPG GitHub">\n')
            for index, (name, url) in enumerate(SOURCES, 1):
                raw, xml = WORK / f"{index}.download", WORK / f"{index}.xml"
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SK-CZ-EPG/1.0"})
                    with urllib.request.urlopen(req, timeout=90) as response, raw.open("wb") as dst:
                        shutil.copyfileobj(response, dst, 256 * 1024)
                    with raw.open("rb") as f:
                        magic = f.read(2)
                    if magic == b"\x1f\x8b":
                        with gzip.open(raw, "rb") as src, xml.open("wb") as dst:
                            shutil.copyfileobj(src, dst, 256 * 1024)
                        raw.unlink(missing_ok=True)
                    else:
                        raw.replace(xml)
                    sc = sp = 0
                    for _, elem in ET.iterparse(str(xml), events=("end",)):
                        t = tagname(elem.tag)
                        if t == "channel":
                            sc += 1
                            ident = elem.get("id", "")
                            key = "C|" + ident
                            if ident and db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (key,)).rowcount:
                                out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                channels += 1
                        elif t == "programme":
                            sp += 1
                            title = "".join(c.text or "" for c in elem if tagname(c.tag) == "title")
                            key = "P|" + "|".join((elem.get("channel", ""), elem.get("start", ""), elem.get("stop", ""), title))
                            if db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (key,)).rowcount:
                                out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                programmes += 1
                        elem.clear()
                    db.commit()
                    source_report.append(f"OK {name}: {sc} channels, {sp} programmes")
                    print(source_report[-1], flush=True)
                except Exception as exc:
                    db.commit()
                    source_report.append(f"ERROR {name}: {str(exc)[:240]}")
                    print(source_report[-1], flush=True)
            out.write(b"</tv>\n")
        if programmes == 0:
            raise RuntimeError("No programme data received; existing published EPG was not replaced.")
        tmp.replace(OUT)
        status = [
            "Last successful update: " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            f"Unique channels: {channels}",
            f"Unique programmes: {programmes}",
            *source_report,
        ]
        Path("public/status.txt").write_text("\n".join(status) + "\n", encoding="utf-8")
        print(f"SUCCESS: {channels} channels, {programmes} programmes, {OUT.stat().st_size} bytes", flush=True)
    finally:
        db.close()

if __name__ == "__main__":
    main()
