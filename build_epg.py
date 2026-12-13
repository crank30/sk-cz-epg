#!/usr/bin/env python3
"""Build a playlist-filtered XMLTV EPG with exact-ID and display-name matching."""
import gzip, json, re, shutil, sqlite3, time, urllib.request, unicodedata
from pathlib import Path
import xml.etree.ElementTree as ET

# Prefer dedicated Slovak and Czech feeds before broad international
# aggregators. When multiple feeds list the same programme slot, this makes
# SK/CZ metadata appear first in the merged XMLTV for clients that choose the
# first matching entry.
SOURCES = [
    ("Open-EPG Slovakia", "https://www.open-epg.com/files/slovakia.xml.gz"),
    ("Free-EPG Slovakia", "https://free-epg.de/api/epg/sk.xml.gz"),
    ("Open-EPG Czech", "https://www.open-epg.com/files/czech.xml.gz"),
    ("Teleonline", "https://teleonline.github.io/epg/epg.xml.gz"),
    ("EPGshare ALL SOURCES1", "https://epgshare01.online/epgshare01/epg_ripper_ALL_SOURCES1.xml.gz"),
    ("epg.today Central Europe", "https://epg.today/free/centraleurope.xml.gz"),
]
WORK, OUT = Path(".work"), Path("public/epg.xml")

# Alternate XMLTV display names used by common SK/CZ EPG providers.
ALIASES = {
    "Nova.Gold.cz": ["Nova Krimi", "Nova Gold"],
    "Prima.COOL.cz": ["Prima Cool", "Prima COOL"],
    "Prima.Max.cz": ["Prima Max", "Prima MAX"],
    "Prima.Zoom.cz": ["Prima Zoom", "Prima ZOOM"],
    "Prima.Love.cz": ["Prima Love"],
    "Prima.LOVE.SK.cz": ["Prima Love SK"],
    "TV.Barrandov.cz": ["Barrandov", "TV Barrandov"],
    "Kino.Barrandov.cz": ["Kino Barrandov", "Barrandov Kino"],
    "ČT1.cz": ["ČT1", "ČT 1", "CT1"],
    "ČT2.cz": ["ČT2", "ČT 2", "CT2"],
    "ČT24.cz": ["ČT24", "ČT 24", "CT24"],
    "ČT.Sport.cz": ["ČT Sport", "CT Sport"],
    "ČT.Déčko.cz": ["ČT:D", "Déčko", "CT D"],
    "ČT.art.cz": ["ČT art", "CT art"],
    "CTSportPlus.cz": ["ČT Sport Plus", "ČT Sport+"],
    "Jednotka.HD.sk": ["Jednotka", "STVR 1", "RTVS 1"],
    "Dvojka.HD.sk": ["Dvojka", "STVR 2", "RTVS 2"],
    ":24.HD.sk": [":24", "STVR :24", "RTVS :24", "RTVS 24"],
    ":ŠPORT.HD.sk": [":ŠPORT", ":Sport", "STVR Šport", "RTVS Šport"],
}

def tagname(tag):
    return tag.rsplit("}", 1)[-1]

def norm(value):
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(c for c in value if not unicodedata.combining(c)).lower()
    value = re.sub(r"\b(fhd|uhd|hd|sd|4k|hevc|sk|cz|czech|czechia|republic|united|states|slovakia|slovak|poland|polish)\b", "", value)
    return re.sub(r"[^a-z0-9]+", "", value)

def display_names(elem):
    return [child.text or "" for child in elem if tagname(child.tag) == "display-name"]

def main():
    rows = json.loads(Path("channels.json").read_text(encoding="utf-8"))
    wanted = {row["id"]: row for row in rows if row.get("id")}
    if not wanted:
        raise RuntimeError("channels.json contains no tvg-id values")

    # Only use a display-name alias when it points to one playlist channel.
    name_targets = {}
    ambiguous = set()
    for ident, row in wanted.items():
        names = [row.get("name", ""), *ALIASES.get(ident, [])]
        for name in names:
            key = norm(name)
            if not key:
                continue
            if key in name_targets and name_targets[key] != ident:
                ambiguous.add(key)
            else:
                name_targets[key] = ident
    for key in ambiguous:
        name_targets.pop(key, None)

    WORK.mkdir(exist_ok=True)
    OUT.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(WORK / "seen.sqlite")
    db.execute("DROP TABLE IF EXISTS seen")
    db.execute("CREATE TABLE seen (k TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE programme_rows (k TEXT PRIMARY KEY, xml BLOB NOT NULL)")
    ch_tmp, pr_tmp = WORK / "channels.xmlpart", WORK / "programmes.xmlpart"
    channels = programmes = 0
    source_report = []
    matched_ids = set()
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

                    source_map = {}
                    sc = sp = 0
                    for _, elem in ET.iterparse(str(xml), events=("end",)):
                        t = tagname(elem.tag)
                        if t == "channel":
                            source_id = elem.get("id", "")
                            target_id = source_id if source_id in wanted else None
                            if target_id is None:
                                for label in display_names(elem):
                                    target_id = name_targets.get(norm(label))
                                    if target_id:
                                        break
                            if target_id:
                                source_map[source_id] = target_id
                                sc += 1
                                if db.execute("INSERT OR IGNORE INTO seen VALUES (?)", ("C|" + target_id,)).rowcount:
                                    elem.set("id", target_id)
                                    ch_out.write(ET.tostring(elem, encoding="utf-8") + b"\n")
                                    channels += 1
                                matched_ids.add(target_id)
                            elem.clear()
                        elif t == "programme":
                            source_id = elem.get("channel", "")
                            target_id = source_map.get(source_id)
                            if target_id:
                                sp += 1
                                elem.set("channel", target_id)
                                # Keep the best available title language in each programme.
                                # Prefer Slovak, then Czech; if neither exists, retain the
                                # provider's original title as a fallback.
                                title_nodes = [c for c in elem if tagname(c.tag) == "title"]
                                preferred = []
                                for node in title_nodes:
                                    lang = (node.get("lang") or "").lower().replace("_", "-")
                                    if lang == "sk" or lang.startswith("sk-"):
                                        preferred.append((0, node))
                                    elif lang == "cs" or lang.startswith("cs-"):
                                        preferred.append((1, node))
                                if preferred:
                                    best_rank = min(rank for rank, _ in preferred)
                                    keep = next(node for rank, node in preferred if rank == best_rank)
                                    for node in title_nodes:
                                        if node is not keep:
                                            elem.remove(node)
                                elif title_nodes:
                                    # If every title is explicitly tagged with a
                                    # non-SK/CZ language, do not publish that foreign
                                    # title. Keep untagged titles as a fallback because
                                    # many XMLTV providers omit the lang attribute.
                                    langs = [(node.get("lang") or "").strip() for node in title_nodes]
                                    if all(langs):
                                        elem.clear()
                                        continue
                                    else:
                                        # Remove explicitly foreign titles while retaining
                                        # an untagged fallback title from the same entry.
                                        for node, lang in zip(title_nodes, langs):
                                            if lang:
                                                elem.remove(node)

                                # Merge duplicate timeslots instead of discarding later
                                # feeds: they may contain the missing synopsis/subtitle.
                                key = "P|" + "|".join((target_id, elem.get("start", ""), elem.get("stop", "")))
                                existing = db.execute("SELECT xml FROM programme_rows WHERE k=?", (key,)).fetchone()
                                if existing:
                                    base = ET.fromstring(existing[0])
                                    present = {tagname(child.tag) for child in base}
                                    for child in elem:
                                        child_tag = tagname(child.tag)
                                        if child_tag in ("desc", "sub-title", "category") and child_tag not in present:
                                            lang = (child.get("lang") or "").lower().replace("_", "-")
                                            if not lang or lang == "sk" or lang.startswith("sk-") or lang == "cs" or lang.startswith("cs-"):
                                                base.append(child)
                                                present.add(child_tag)
                                    db.execute("UPDATE programme_rows SET xml=? WHERE k=?",
                                               (ET.tostring(base, encoding="utf-8"), key))
                                else:
                                    db.execute("INSERT INTO programme_rows VALUES (?, ?)",
                                               (key, ET.tostring(elem, encoding="utf-8")))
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
        with pr_tmp.open("wb") as pr_out:
            for (programme_xml,) in db.execute("SELECT xml FROM programme_rows ORDER BY rowid"):
                pr_out.write(programme_xml + b"\n")
        tmp = OUT.with_suffix(".xml.tmp")
        with tmp.open("wb") as out, ch_tmp.open("rb") as ch_in, pr_tmp.open("rb") as pr_in:
            out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="SK-CZ EPG GitHub">\n')
            shutil.copyfileobj(ch_in, out, 256 * 1024)
            shutil.copyfileobj(pr_in, out, 256 * 1024)
            out.write(b"</tv>\n")
        ET.parse(tmp)
        tmp.replace(OUT)
        missing = sorted(set(wanted) - matched_ids)
        status = [
            "Last successful update: " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            f"Playlist channels requested: {len(wanted)}",
            f"Matched XMLTV channels: {channels}",
            f"Matched programmes: {programmes}",
            f"Playlist channels with EPG: {len(matched_ids)}",
            "Playlist channels without EPG: " + (", ".join(wanted[i].get("name", i) for i in missing) if missing else "none"),
            f"Output bytes: {OUT.stat().st_size}",
            *source_report,
        ]
        Path("public/status.txt").write_text("\n".join(status) + "\n", encoding="utf-8")
        print(f"SUCCESS: {channels} channels, {programmes} programmes, {OUT.stat().st_size} bytes", flush=True)
    finally:
        db.close()

if __name__ == "__main__":
    main()
