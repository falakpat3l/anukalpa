"""Build the data files the app reads, one per country, from public official lists.

Inputs (put the downloaded files in backend/sources/, exactly as downloaded):
  India   backend/brands.csv                         hand-made list: brand, form, salts
  US      drug-ndc-0001-of-0001.json.zip            FDA NDC directory (public domain)
          https://download.open.fda.gov/drug/ndc/drug-ndc-0001-of-0001.json.zip
  Canada  allfiles.zip                              Health Canada Drug Product Database (Open Government Licence)
          https://www.canada.ca/content/dam/hc-sc/documents/services/drug-product-database/allfiles.zip
  EU      medicines-output-medicines-report_en.xlsx EMA list of centrally authorised medicines
          https://www.ema.europa.eu/en/documents/report/medicines-output-medicines-report_en.xlsx
A missing file is skipped, so the app works with whatever is there.

Output: docs/data/<code>.json (one file per country), docs/data/index.json and docs/data/manifest.json.
manifest.json holds the SHA-256 of index.json and each country file. The page checks every file against it
before using it, so a cut-off or damaged download is never shown as real data.
To keep the files small, repeated text is stored once in four lists and rows point to it by number:
  {"forms": [...], "makers": [...], "salts": [...], "strengths": [...],
   "rows": [[brand, form#, maker#, salt#, strength#, salt#, strength#, ...], ...]}
The page turns each row back into {"b": brand, "s": [[salt, strength], ...], "f": form, "m": maker}.

Run:  python3 backend/build_data.py
Only rewrite manifest.json for the data files already there:  python3 backend/build_data.py --manifest
Mend names in the files already there (no downloads):  python3 backend/build_data.py --repair
"""
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "sources"
OUT = HERE.parent / "docs" / "data"


def mend(text):
    """Some Canadian names were saved twice in different encodings: 'CR\u00c3\u0088ME' -> 'CR\u00c8ME'."""
    if not re.search("[\u00c3\u00e3\u00c2\u00e2][\u0080-\u00bf]", text):
        return text
    try:
        fixed = text.upper().encode("latin-1").decode("utf-8")
    except UnicodeError:
        return text
    return fixed if text.isupper() else fixed.title()


def tidy(text):
    """'ACETAMINOPHEN' -> 'Acetaminophen'; keeps short codes like 'D3' readable."""
    text = mend(text or "")
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text.title() if text.isupper() else text


def add(rows, seen, brand, salts, form, maker):
    """Keep one entry per brand + salts + form."""
    brand = tidy(brand)
    if not brand or not salts:
        return
    key = (brand.lower(), tuple(sorted(s[0].lower() + s[1].lower() for s in salts)), form.lower())
    if key in seen:
        return
    seen.add(key)
    rows.append({"b": brand, "s": salts, "f": tidy(form).lower(), "m": tidy(maker)})


COMPANY = re.compile(r"\b(limited|pharma|pharmaceuticals?|laborator(y|ies)|healthcare|sangh|therapeutics)\b")


def split_form(form, maker, known):
    """A few DISB rows have the company inside the form: 'oral tablet cipla limited' -> 'oral tablet', 'Cipla Limited'."""
    low = form.lower().strip()
    if not COMPANY.search(low):
        return form, maker
    base = max((k for k in known if low.startswith(k + " ")), key=len, default="")
    return (base, maker or low[len(base):].strip().title()) if base else (form, maker)


def india():
    """Hand-made list first (checked by a pharmacist), then the DISB list (C-DAC/NRCeS, CC BY 4.0)."""
    rows, seen = [], set()
    for name in ("brands.csv", "india_disb.csv.gz"):
      if not (HERE / name).exists():
        continue
      opener = gzip.open if name.endswith(".gz") else open
      with opener(HERE / name, "rt", newline="", encoding="utf-8") as f:
        table = list(csv.DictReader(f))
        known = {r["form"].lower().strip() for r in table if not COMPANY.search(r["form"].lower())}
        for r in table:
            form, maker = split_form(r["form"], r.get("maker", "") or "", known)
            salts = []
            for part in r["salts"].split(" + "):
                m = re.match(r"\s*(.+?)\s+([\d.,]+\s*\S.*)$", part.strip())
                salts.append([m.group(1), m.group(2)] if m else [part.strip(), ""])
            add(rows, seen, r["brand"], salts, form, maker)
    return rows


def usa(path):
    rows, seen = [], set()
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            data = json.loads(z.read(z.namelist()[0]))
    else:  # already unzipped
        data = json.loads(path.read_text())
    for p in data["results"]:
        if p.get("product_type") not in ("HUMAN PRESCRIPTION DRUG", "HUMAN OTC DRUG"):
            continue
        salts = [[tidy(a.get("name", "")), re.sub(r"/1$", "", (a.get("strength") or "").lower()).strip()]
                 for a in p.get("active_ingredients", [])]
        add(rows, seen, p.get("brand_name", ""), salts, p.get("dosage_form", ""), p.get("labeler_name", ""))
    return rows


def canada(path):
    """The Drug Product Database files have no header row; columns are by position."""
    if path.is_dir():  # already unzipped into a folder
        def table(_, name):
            with open(path / name, encoding="latin-1", newline="") as f:
                return list(csv.reader(f))
        z = None
    else:
        def table(z, name):
            with z.open(name) as f:
                return list(csv.reader(io.TextIOWrapper(f, encoding="latin-1")))
        z = zipfile.ZipFile(path)
    if True:
        drugs = {r[0]: r for r in table(z, "drug.txt") if len(r) > 4 and r[2].strip().lower() == "human"}
        salts, forms, makers = {}, {}, {}
        for r in table(z, "ingred.txt"):
            if r[0] in drugs:
                salts.setdefault(r[0], []).append([tidy(r[2]), f"{r[4]} {r[5]}".strip().lower()])
        for r in table(z, "form.txt"):
            forms.setdefault(r[0], tidy(r[2]))
        for r in table(z, "comp.txt"):
            makers.setdefault(r[0], tidy(r[3]))
    rows, seen = [], set()
    for code, d in drugs.items():
        add(rows, seen, d[4], salts.get(code, []), forms.get(code, ""), makers.get(code, ""))
    return rows


def europe(path):
    """EMA's report has a few title rows; the header row starts the table."""
    import openpyxl
    sheet = openpyxl.load_workbook(path, read_only=True).active
    rows_iter = sheet.iter_rows(values_only=True)
    header = None
    for r in rows_iter:
        if r and any(isinstance(c, str) and c.strip().lower().startswith("name of medicine") for c in r):
            header = [str(c or "").strip().lower() for c in r]
            break
    if not header:
        raise SystemExit("EMA file: header row not found")

    def col(*words):
        for i, h in enumerate(header):
            if all(w in h for w in words):
                return i
        return None
    i_name, i_sub, i_cat = col("name of medicine"), col("active substance"), col("category")
    i_stat, i_holder = col("status"), col("holder")
    rows, seen = [], set()
    for r in rows_iter:
        if not r or not r[i_name]:
            continue
        if i_cat is not None and str(r[i_cat]).strip().lower() != "human":
            continue
        if i_stat is not None and "authorised" != str(r[i_stat]).strip().lower():
            continue
        salts = [[tidy(s), ""] for s in re.split(r"\s*[/,;]\s*", str(r[i_sub] or "")) if s.strip()]
        add(rows, seen, r[i_name], salts, "", r[i_holder] if i_holder is not None else "")
    return rows


def write(path, text):
    """Write UTF-8 with plain newlines on any computer, so the bytes (and their SHA-256) are the same everywhere."""
    path.write_bytes(text.encode("utf-8"))


def write_manifest():
    """docs/data/manifest.json: the SHA-256 of index.json and of each country file it lists."""
    index = json.loads((OUT / "index.json").read_text(encoding="utf-8"))
    names = ["index.json"] + [f"{c['code']}.json" for c in index]
    files = {n: hashlib.sha256((OUT / n).read_bytes()).hexdigest() for n in names}
    write(OUT / "manifest.json", json.dumps({"files": files}, indent=1) + "\n")
    print(f"manifest.json: {len(files)} files")


def compact(rows):
    """Store each form, maker, salt and strength once; rows refer to them by number."""
    lists = {"forms": {}, "makers": {}, "salts": {}, "strengths": {}}
    num = lambda kind, text: lists[kind].setdefault(text, len(lists[kind]))
    out = []
    for r in rows:
        row = [r["b"], num("forms", r.get("f", "")), num("makers", r.get("m", ""))]
        for salt, strength in r["s"]:
            row += [num("salts", salt), num("strengths", strength)]
        out.append(row)
    return {**{k: list(v) for k, v in lists.items()}, "rows": out}


def expand(data):
    """The compact file back to plain rows (the opposite of compact)."""
    for r in data["rows"]:
        yield {"b": r[0], "f": data["forms"][r[1]], "m": data["makers"][r[2]],
               "s": [[data["salts"][r[i]], data["strengths"][r[i + 1]]] for i in range(3, len(r), 2)]}


def repair():
    """Mend names in the country files already there, without downloading the sources again. India is rebuilt from its lists."""
    index = json.loads((OUT / "index.json").read_text(encoding="utf-8"))
    for c in index:
        path = OUT / f"{c['code']}.json"
        if c["code"] == "IN":
            rows = india()
        else:
            rows = [{**r, "b": mend(r["b"]), "m": mend(r["m"]), "s": [[mend(a), b] for a, b in r["s"]]}
                    for r in expand(json.loads(path.read_text(encoding="utf-8")))]
        rows.sort(key=lambda r: r["b"].lower())
        write(path, json.dumps(compact(rows), ensure_ascii=False, separators=(",", ":")))
        c["count"] = len(rows)
        print(f"{c['name']}: {len(rows)} products")
    write(OUT / "index.json", json.dumps(index, indent=1) + "\n")
    write_manifest()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    sources = [
        ("IN", "India", lambda: india()),
        ("US", "United States", lambda: usa(next(SRC.glob("drug-ndc-0001-of-0001.json*")))),
        ("CA", "Canada", lambda: canada(SRC / "allfiles" if (SRC / "allfiles").is_dir() else SRC / "allfiles.zip")),
        ("EU", "European Union", lambda: europe(SRC / "medicines-output-medicines-report_en.xlsx")),
    ]
    files = {"US": "drug-ndc-0001-of-0001.json.zip", "CA": "allfiles.zip", "EU": "medicines-output-medicines-report_en.xlsx"}
    index = []
    for code, name, load in sources:
        if code in files and not list(SRC.glob(files[code] + "*")) and not list(SRC.glob(files[code].replace(".zip", ""))):
            print(f"{name}: source file not found, skipped")
            continue
        rows = load()
        rows.sort(key=lambda r: r["b"].lower())
        write(OUT / f"{code}.json", json.dumps(compact(rows), ensure_ascii=False, separators=(",", ":")))
        index.append({"code": code, "name": name, "count": len(rows)})
        print(f"{name}: {len(rows)} products")
    write(OUT / "index.json", json.dumps(index, indent=1) + "\n")
    write_manifest()
    old = OUT / "medicines.json"
    if old.exists():
        old.unlink()


if __name__ == "__main__":
    if "--manifest" in sys.argv[1:]:
        write_manifest()
    elif "--repair" in sys.argv[1:]:
        repair()
    else:
        main()
