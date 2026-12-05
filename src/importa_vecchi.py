import argparse
import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
import yaml

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

from classifier import Classifier
from storage import Storage

UFFICIO_CODES = {
    "alavpub": "UFFICIO TECNICO - LAVORI PUBBLICI",
    "aurb": "UFFICIO URBANISTICA ED EDILIZIA",
    "aaffgen": "UFFICIO AFFARI GENERALI",
    "aecofin": "UFFICIO ECONOMICO FINANZIARIO E TRIBUTI",
    "atrib": "UFFICIO TRIBUTI",
    "apolmun": "POLIZIA LOCALE",
    "ademog": "UFFICIO DEMOGRAFICO E STATO CIVILE",
}

TIPO_CODES = {
    "ode": ("Determinazioni", "03_Determine"),
    "de": ("Determinazioni", "03_Determine"),
    "or": ("Ordinanze", "04_Ordinanze"),
    "dc": ("Delibere di Consiglio", "01_Delibere_Consiglio"),
    "dg": ("Delibere di Giunta", "02_Delibere_Giunta"),
    "ds": ("Decreti Sindacali", "06_Decreti_Sindacali"),
    "av": ("Bandi Gare e Avvisi", "05_Bandi_Gare_Avvisi"),
    "ba": ("Bandi Gare e Avvisi", "05_Bandi_Gare_Avvisi"),
    "pu": ("Stato Civile e Pubblicazioni", "08_Stato_Civile_Pubblicazioni"),
}

def extract_pdf_text(pdf_path: Path, max_pages: int = 2) -> str:
    if not PdfReader or pdf_path.suffix.lower() != ".pdf":
        return ""
    try:
        reader = PdfReader(str(pdf_path))
        chunks = []
        for page in reader.pages[:max_pages]:
            txt = page.extract_text() or ""
            chunks.append(txt)
        return "\n".join(chunks)
    except Exception:
        return ""

def guess_metadata_from_text_and_name(files: list[Path], reg_num: str, classifier: Classifier):
    combined_names = " ".join(f.name for f in files)
    lower_names = combined_names.lower()

    categoria_orig = "Atto Storico Importato"
    folder_cat = None
    ufficio = "NON SPECIFICATO"

    # 1. Prova dai codici standard nel nome file: albopretorio_000001557_001_ode_alavpub_1047.pdf
    m_code = re.search(r"albopretorio_\d+_\d+_([a-z]+)_([a-z]+)_", lower_names)
    if m_code:
        t_code, u_code = m_code.group(1), m_code.group(2)
        if t_code in TIPO_CODES:
            categoria_orig, folder_cat = TIPO_CODES[t_code]
        if u_code in UFFICIO_CODES:
            ufficio = UFFICIO_CODES[u_code]

    # 2. Indizi espliciti nei nomi file
    if not folder_cat:
        if "deliberadic" in lower_names or "consiglio" in lower_names:
            categoria_orig, folder_cat = "Delibere di Consiglio", "01_Delibere_Consiglio"
        elif "deliberadig" in lower_names or "giunta" in lower_names:
            categoria_orig, folder_cat = "Delibere di Giunta", "02_Delibere_Giunta"
        elif "determina" in lower_names:
            categoria_orig, folder_cat = "Determinazioni", "03_Determine"
        elif "ordinanza" in lower_names:
            categoria_orig, folder_cat = "Ordinanze", "04_Ordinanze"
        elif "bilancio" in lower_names or "rendiconto" in lower_names or "revisore" in lower_names:
            categoria_orig, folder_cat = "Bilancio e Contabilità", "03_Determine"

    # 3. Estrai testo dai PDF per oggetto, data e conferma categoria
    pdf_texts = []
    for f in sorted(files, key=lambda x: x.name):
        t = extract_pdf_text(f)
        if t.strip():
            pdf_texts.append(t)
    full_text = "\n".join(pdf_texts)

    # Cerca data nel testo (es. 14/05/2026 o 14.05.2026) o nel nome file (img20260916)
    pub_date = ""
    m_date = re.search(r"\b([0-3]\d)[/.-]([01]\d)[/.-](20\d{2})\b", full_text)
    if m_date:
        pub_date = f"{m_date.group(1)}/{m_date.group(2)}/{m_date.group(3)}"
    else:
        m_img = re.search(r"(20\d{2})([01]\d)([0-3]\d)", lower_names)
        if m_img:
            pub_date = f"{m_img.group(3)}/{m_img.group(2)}/{m_img.group(1)}"

    anno = pub_date.split("/")[-1] if "/" in pub_date else "2026"
    if not pub_date:
        m_yr = re.search(r"\b(202[3-7])\b", combined_names + " " + full_text)
        if m_yr:
            anno = m_yr.group(1)
        pub_date = f"01/01/{anno}"

    # Cerca riga OGGETTO nel PDF
    oggetto = ""
    m_ogg = re.search(r"OGGETTO\s*[:\-]\s*(.+?)(?:\n\s*\n|\nIL RESPONSABILE|\nIL SINDACO|\nPREMESSO|\nVISTO|\nRICHIAMAT)", full_text, re.IGNORECASE | re.DOTALL)
    if m_ogg:
        oggetto = re.sub(r"\s+", " ", m_ogg.group(1)).strip()[:280]

    if not oggetto:
        # Pulisci il nome del file principale come fallback oggetto
        main_stem = sorted(files, key=lambda x: x.name)[0].stem
        clean_stem = re.sub(r"^albopretorio_\d+_\d+_", "", main_stem, flags=re.IGNORECASE)
        oggetto = f"ATTO STORICO BOX ({clean_stem})"

    # Raffina categoria con il Classifier ufficiale del progetto
    atto_dict = {
        "anno": anno,
        "num_registro": reg_num,
        "categoria_orig": categoria_orig,
        "ufficio": ufficio,
        "oggetto": oggetto + " " + full_text[:600],
        "data_pub_inizio": pub_date,
        "data_pub_fine": pub_date,
    }
    if not folder_cat:
        folder_cat = classifier.classify(atto_dict["categoria_orig"], atto_dict["oggetto"])

    atto_dict["oggetto"] = oggetto
    return atto_dict, folder_cat

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Mostra cosa farebbe senza spostare file")
    args = parser.parse_args()

    base_dir = Path.home() / "albo-parghelia"
    with open(base_dir / "config" / "config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    with open(base_dir / "config" / "rules.yaml", "r", encoding="utf-8") as f:
        rules = yaml.safe_load(f)

    output_dir = Path(cfg["paths"]["output_dir"]).expanduser()
    db_path = Path(cfg["paths"]["db_path"]).expanduser()
    source_dir = output_dir / "Albopretorio_Da_Sistemare"

    if not source_dir.exists():
        print(f"Cartella non trovata: {source_dir}")
        return

    classifier = Classifier(base_dir / "config" / "rules.yaml")
    storage = Storage(db_path, output_dir)

    # Raggruppa file per numero di registro (o file singolo se senza numero)
    groups: dict[str, list[Path]] = {}
    orphan_idx = 900000
    for item in sorted(source_dir.rglob("*")):
        if not item.is_file():
            continue
        if item.name.startswith(".") or item.name.startswith("Icon"):
            continue
        m_reg = re.search(r"albopretorio_0*(\d+)_", item.name, re.IGNORECASE)
        if m_reg:
            reg = m_reg.group(1)
        else:
            orphan_idx += 1
            reg = str(orphan_idx)
        groups.setdefault(reg, []).append(item)

    print(f"Trovati {len(groups)} atti da elaborare in {source_dir}\n")

    cur = storage.conn.cursor()
    cur.execute("SELECT anno, num_registro FROM atti")
    existing = {(str(r["anno"]), str(r["num_registro"])) for r in cur.fetchall()}

    imported = 0
    skipped = 0

    for reg, files in sorted(groups.items(), key=lambda x: int(x[0])):
        atto_dict, folder_cat = guess_metadata_from_text_and_name(files, reg, classifier)
        anno = str(atto_dict["anno"])

        if (anno, reg) in existing:
            print(f"[SKIP - GIÀ PRESENTE] Reg.{reg}/{anno} -> {[f.name for f in files]}")
            skipped += 1
            continue

        rel_target = classifier.build_rel_path(atto_dict, folder_cat)
        dest_folder = output_dir / rel_target

        print(f"[OK] Reg.{reg}/{anno} -> {rel_target}")
        print(f"     Ufficio: {atto_dict['ufficio']} | Oggetto: {atto_dict['oggetto'][:90]}")

        if not args.dry_run:
            dest_folder.mkdir(parents=True, exist_ok=True)
            for f in files:
                shutil.move(str(f), str(dest_folder / f.name))

            meta_file = dest_folder / f"Reg{reg}_metadati.json"
            with open(meta_file, "w", encoding="utf-8") as mf:
                json.dump(atto_dict, mf, ensure_ascii=False, indent=2)

            chiave = f"{anno}_{reg.zfill(6)}"
            record = {
                "chiave_atto": chiave,
                "anno": anno,
                "num_registro": reg,
                "categoria_orig": atto_dict["categoria_orig"],
                "categoria_locale": folder_cat,
                "ufficio": atto_dict["ufficio"],
                "oggetto": atto_dict["oggetto"],
                "data_pub_inizio": atto_dict["data_pub_inizio"],
                "data_pub_fine": atto_dict["data_pub_fine"],
                "folder_rel_path": rel_target,
                "status": "OK",
            }
            storage.upsert_atto(record)
            imported += 1

    if not args.dry_run:
        csv_path = storage.export_csv()
        # Rimuovi la cartella sorgente se rimasta vuota (o con soli file nascosti macOS)
        remaining = [p for p in source_dir.rglob("*") if p.is_file() and not p.name.startswith(".") and not p.name.startswith("Icon")]
        if not remaining:
            shutil.rmtree(source_dir, ignore_errors=True)
        print(f"\n✅ Importati {imported} atti (saltati {skipped} già presenti).")
        print(f"📄 Indice aggiornato: {csv_path}")
    else:
        print(f"\n🔍 Simulazione completata: {len(groups) - skipped} da importare, {skipped} già presenti.")

    storage.close()

if __name__ == "__main__":
    main()
