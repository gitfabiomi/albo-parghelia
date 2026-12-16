import re
import unicodedata
from pathlib import Path
from typing import Any, Dict
import yaml


class PecClassifier:
    def __init__(self, rules_path: str, base_subdir: str = "10_PEC_Legalmail", max_slug_len: int = 60):
        with open(rules_path, "r", encoding="utf-8") as f:
            self.rules = yaml.safe_load(f)
        self.base_subdir = base_subdir
        self.max_slug_len = max_slug_len

    def classify(self, mittente: str, oggetto: str, extra_text: str = "") -> str:
        haystack = f"{mittente} {oggetto} {extra_text}".lower()
        for entry in self.rules.get("rules", []):
            for kw in entry.get("match", []):
                if kw.lower() in haystack:
                    return entry["folder"]
        return self.rules.get("default_folder", "99_Altre_PEC")

    def slugify(self, text: str) -> str:
        norm = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
        norm = re.sub(r"[^a-zA-Z0-9]+", "-", norm.lower()).strip("-")
        return norm[: self.max_slug_len].rstrip("-") or "pec"

    def build_rel_path(self, meta: Dict[str, Any], folder_cat: str, short_hash: str) -> str:
        date_ymd = meta.get("data_ymd") or "0000-00-00"
        anno = meta.get("anno") or "2026"
        prot = f"Prot{meta['protocollo']}_" if meta.get("protocollo") else ""
        slug = self.slugify(meta.get("oggetto", ""))
        folder_name = f"{date_ymd}_{prot}{slug}_{short_hash[:6]}"
        return str(Path(self.base_subdir) / folder_cat / anno / folder_name)
