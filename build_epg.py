#!/usr/bin/env python3
"""Build a playlist-filtered XMLTV EPG, preserving nested XMLTV fields."""
import gzip, json, shutil, sqlite3, time, urllib.request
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
WORK, OUT = Path(".work"), Path("public/epg.xml")

def tagname(tag):
    return tag.rsplit("}", 1)[-1]

def main():
    wanted_rows = json.loads(Path("channels.json").read_text(encoding="utf-8"))
    wanted = {row["id"] for row in wanted_rows if row.get("id")}
    if not wanted:
        raise RuntimeError("channels.json contains no tvg-id values")
    WORK.mkdir(exist_ok=True)
    OUT.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(WORK / "seen.sqlite")
    db.execute("DROP TABLE IF EXISTS seen")
    db.execute("CREATE TABLE seen (k TEXT PRIMARY KEY)")
    ch_tmp, pr_tmp = WORK / "channels.xmlpart", WORK / "programmes.xmlpart"
    channels = programmes = 0
    source_report = []
    try:
        with ch_tmp.open("wb") as ch_out, pr_tmp.open("wb") as pr_out:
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
                            ident = elem.get("id", "")
                            if ident in wanted:
                                sc += 1
                                if db.execute("INSERT OR IGNORE INTO seen VALUES (?)", ("C|" + ident,)).rowcount:
                                    ch_out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                    channels += 1
                            elem.clear()
                        elif t == "programme":
                            channel_id = elem.get("channel", "")
                            if channel_id in wanted:
                                sp += 1
                                title = "".join(c.text or "" for c in elem if tagname(c.tag) == "title")
                                key = "P|" + "|".join((channel_id, elem.get("start", ""), elem.get("stop", ""), title))
                                if db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (key,)).rowcount:
                                    pr_out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                    programmes += 1
                            elem.clear()
                    db.commit()
                    source_report.append(f"OK {name}: {sc} matched channels, {sp} matched programmes")
                    print(source_report[-1], flush=True)
                except Exception as exc:
                    db.commit()
                    source_report.append(f"ERROR {name}: {str(exc)[:240]}")
                    print(source_report[-1], flush=True)
        if programmes == 0:
            raise RuntimeError("No matching programmes found; refusing to publish an empty EPG.")
        tmp = OUT.with_suffix(".xml.tmp")
        with tmp.open("wb") as out, ch_tmp.open("rb") as ch_in, pr_tmp.open("rb") as pr_in:
            out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="SK-CZ EPG GitHub">\n')
            shutil.copyfileobj(ch_in, out, 256 * 1024)
            shutil.copyfileobj(pr_in, out, 256 * 1024)
            out.write(b"</tv>\n")
        ET.parse(tmp)
        tmp.replace(OUT)
        status = [
            "Last successful update: " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            f"Playlist channels requested: {len(wanted)}",
            f"Matched XMLTV channels: {channels}",
            f"Matched programmes: {programmes}",
            f"Output bytes: {OUT.stat().st_size}",
            *source_report,
        ]
        Path("public/status.txt").write_text("\n".join(status) + "\n", encoding="utf-8")
        print(f"SUCCESS: {channels} channels, {programmes} programmes, {OUT.stat().st_size} bytes", flush=True)
    finally:
        db.close()

if __name__ == "__main__":
    main()
