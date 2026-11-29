#!/usr/bin/env python3
"""Holt die Sonntagsfrage anderer Institute (nicht Forschungsgruppe Wahlen/Politbarometer, die holt
update_data.py) von wahlrecht.de und pflegt data/bundestag-institute.csv.

Im Unterschied zu den Landtagsseiten (eine Seite je Land, alle Institute schon in einer Tabelle mit
Institut-Spalte) hat auf Bundesebene jedes Institut seine eigene Seite im selben Tabellenformat wie
politbarometer.htm. Dieses Skript holt sie einzeln und markiert jede Zeile selbst mit dem
Institutsnamen. Wahlergebnis-Zeilen werden übersprungen - die stehen schon (einmal, nicht pro
Institut dupliziert) in politbarometer.csv.

Jedes Institut wird einzeln behandelt: scheitert eins (Seite umgebaut, leer, ...), bleiben dessen
bisherige Zeilen unangetastet und die übrigen Institute werden trotzdem aktualisiert. Nur wenn JEDES
Institut scheitert, bricht das Skript mit Fehlercode 1 ab.
"""
from __future__ import annotations

import csv
import html
import re
import sys
import time
import urllib.request
from pathlib import Path

BASE = "https://www.wahlrecht.de/umfragen/"
USER_AGENT = "politbarometer-verlauf (+https://github.com/mlorenz42/politbarometer)"

CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "bundestag-institute.csv"
PARTIES = ["CDU/CSU", "SPD", "GRÜNE", "FDP", "LINKE", "AfD", "BSW", "FW", "PIRATEN", "Sonstige"]
FIELDS = ["institut", "date"] + PARTIES + ["n", "period"]
MIN_ROWS = 20  # deutlich weniger als Politbarometer: andere Institute haben oft nur 1-2 Wahlperioden

# Name -> Seite unter /umfragen/. "Forschungsgruppe Wahlen" fehlt bewusst (eigenes Skript/eigene CSV).
INSTITUTES = {
    "INSA": "insa.htm",
    "Forsa": "forsa.htm",
    "Allensbach": "allensbach.htm",
    "GMS": "gms.htm",
    "Infratest dimap": "dimap.htm",
    "Emnid": "emnid.htm",
    "Ipsos": "ipsos.htm",
    "YouGov": "yougov.htm",
}


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def table_rows(page: str) -> list[list[str]]:
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        cells = [
            html.unescape(re.sub(r"<[^>]+>", "", td)).replace("\xa0", " ").strip()
            for td in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)
        ]
        if any(cells):
            rows.append(cells)
    return rows


def number(cell: str):
    m = re.fullmatch(r"(\d+(?:,\d+)?)\s*%", cell.strip())
    return float(m.group(1).replace(",", ".")) if m else None


def parse_n(cell: str):
    digits = re.sub(r"\D", "", cell.rpartition("•")[2] or cell)
    return int(digits) if digits else None


def parse_institute(page: str, institut: str, source: str) -> list[dict]:
    rows = table_rows(page)
    # Kein Verlass auf eine leere erste Spalte: Allensbach/Forsa/... haben dort "", INSA schreibt "Datum"
    # hinein. "Sonstige" statt "Befragte" als rechter Rand der Parteispalten, weil manche Institute
    # dazwischen noch eine "Nichtwähler/Unentschl."-Spalte haben, die den Abstand zu "Befragte" verändert.
    header = next((r for r in rows if "CDU/CSU" in r and "Sonstige" in r and "Befragte" in r), None)
    if header is None:
        raise ValueError("%s: Tabellenkopf nicht gefunden" % source)
    names = header[2 : header.index("Sonstige") + 1]
    for name in names:
        if name not in PARTIES:
            print("::warning::%s: unbekannte Spalte '%s' wird ignoriert" % (source, name))
    resp_i = header.index("Befragte")
    period_i = header.index("Zeitraum") if "Zeitraum" in header else None

    records = []
    for r in rows:
        if not re.fullmatch(r"\d\d\.\d\d\.\d{4}", r[0] if r else ""):
            continue
        rest = r[2 + len(names) :]
        if any("wahl" in c.lower() for c in rest):
            continue  # Wahlergebnis - steht schon einmalig in politbarometer.csv
        rec = {"institut": institut, "date": "%s-%s-%s" % (r[0][6:], r[0][3:5], r[0][:2])}
        for name, cell in zip(names, r[2 : 2 + len(names)]):
            if name not in PARTIES or not cell or cell in ("–", "-"):
                continue
            if name == "Sonstige" and ("PIRATEN" in cell or "Sonst" in cell):
                # Manche Institute quetschen PIRATEN mit in die Sonstige-Zelle (wie 2013 beim Politbarometer)
                mp = re.search(r"PIRATEN\s*(\d+(?:,\d+)?)\s*%", cell)
                ms = re.search(r"Sonst\.\s*(\d+(?:,\d+)?)\s*%", cell)
                if mp:
                    rec["PIRATEN"] = float(mp.group(1).replace(",", "."))
                if ms:
                    rec["Sonstige"] = float(ms.group(1).replace(",", "."))
                continue
            value = number(cell)
            if value is not None:
                rec[name] = value
        if len(r) > resp_i and r[resp_i]:
            rec["n"] = parse_n(r[resp_i])
        if period_i is not None and len(r) > period_i:
            rec["period"] = r[period_i]
        records.append(rec)
    if not records:
        raise ValueError("%s: keine Umfragezeilen gefunden" % source)
    return records


def read_csv() -> dict:
    if not CSV_PATH.exists():
        return {}
    with CSV_PATH.open(encoding="utf-8", newline="") as fh:
        return {(r["institut"], r["date"]): r for r in csv.DictReader(fh)}


def cell_text(rec: dict, field: str) -> str:
    value = rec.get(field, "")
    if isinstance(value, float):
        return "%g" % value
    return "" if value is None else str(value)


def write_csv(data: dict) -> None:
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(FIELDS)
        for key in sorted(data):
            writer.writerow([cell_text(data[key], f) for f in FIELDS])


def main() -> int:
    existing = read_csv()
    merged = dict(existing)
    ok = 0
    for i, (institut, page) in enumerate(INSTITUTES.items()):
        if i:
            time.sleep(2)  # ehrenamtlich betriebene Seite: nicht hetzen
        url = BASE + page
        try:
            recs = parse_institute(fetch(url), institut, url)
            if len(recs) < MIN_ROWS:
                raise ValueError("nur %d Zeilen (erwartet > %d)" % (len(recs), MIN_ROWS))
        except Exception as exc:  # noqa: BLE001 - jede Störung soll diese eine Quelle unberührt lassen
            print("::warning::%s: %s - bisherige Daten bleiben stehen" % (institut, exc), file=sys.stderr)
            continue
        ok += 1
        print("%s: %d Zeilen" % (institut, len(recs)))
        for rec in recs:
            merged[(rec["institut"], rec["date"])] = rec

    if ok == 0:
        print("Kein einziges Institut konnte aktualisiert werden, Abbruch.", file=sys.stderr)
        return 1
    write_csv(merged)
    print("CSV: %d Zeilen von %d/%d Instituten aktualisiert" % (len(merged), ok, len(INSTITUTES)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
