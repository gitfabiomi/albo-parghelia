import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List
import yaml


class Classifier:
    def __init__(self, rules_path: str, max_slug_len: int = 60):
        with open(rules_path, "r", encoding="utf-8") as f:
            self.rules = yaml.safe_load(f)
        self.max_slug_len = max_slug_len

    def get_all_category_folders(self) -> List[str]:
        folders = set()
        for entry in self.rules.get("tipo_atto_map", []):
            folders.add(entry["folder"])
        for entry in self.rules.get("oggetto_regex_fallback", []):
            folders.add(entry["folder"])
        folders.add(self.rules.get("default_folder", "99_Altro_Da_Classificare"))
        return sorted(folders)

    def ensure_folder_tree(self, output_dir: Path, years: List[str]) -> None:
        """Crea tutte le cartelle categoria con dentro le sottocartelle per ogni anno."""
        for cat in self.get_all_category_folders():
            for yr in years:
                (output_dir / cat / str(yr)).mkdir(parents=True, exist_ok=True)

    def classify(self, categoria_orig: str, oggetto: str) -> str:
        cat_low = (categoria_orig or "").lower().strip()
        obj_low = (oggetto or "").lower().strip()

        for entry in self.rules.get("tipo_atto_map", []):
            for kw in entry.get("match", []):
                if kw.lower() in cat_low:
                    return entry["folder"]

        for entry in self.rules.get("oggetto_regex_fallback", []):
            if re.search(entry["pattern"], obj_low, flags=re.IGNORECASE):
                return entry["folder"]

        return self.rules.get("default_folder", "99_Altro_Da_Classificare")

    def extract_document_year(self, atto: Dict[str, Any]) -> str:
        """Estrae l'anno reale dell'atto dall'oggetto (es. DEL 04/12/2026 o 672/2026), fallback su pubblicazione."""
        oggetto = atto.get("oggetto", "")
        # Cerca date tipo GG/MM/AAAA nell'oggetto
        m_date = re.search(r"\b\d{1,2}/\d{1,2}/(20\d{2})\b", oggetto)
        if m_date:
            return m_date.group(1)
        # Cerca riferimenti tipo /2026
        m_slash = re.search(r"/(20\d{2})\b", oggetto)
        if m_slash:
            return m_slash.group(1)
        # Fallback su data pubblicazione
        pub = atto.get("data_pub_inizio", "")
        if "/" in pub:
            return pub.split("/")[-1]
        return str(atto.get("anno", "2026"))

    def slugify(self, text: str) -> str:
        norm = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
        norm = re.sub(r"[^a-zA-Z0-9]+", "-", norm.lower()).strip("-")
        return norm[: self.max_slug_len].rstrip("-") or "atto"

    def build_rel_path(self, atto: Dict[str, Any], folder_cat: str) -> str:
        data_inizio = atto.get("data_pub_inizio", "")
        parts = data_inizio.split("/")
        if len(parts) == 3:
            iso_date = f"{parts[2]}-{parts[1]}-{parts[0]}"
        else:
            iso_date = "0000-00-00"

        doc_year = self.extract_document_year(atto)
        reg = str(atto.get("num_registro", "0")).zfill(4)
        slug = self.slugify(atto.get("oggetto", ""))
        folder_name = f"{iso_date}_Reg{reg}_{slug}"
        # Struttura: Categoria / Anno_Documento / Cartella_Atto
        return str(Path(folder_cat) / doc_year / folder_name)
