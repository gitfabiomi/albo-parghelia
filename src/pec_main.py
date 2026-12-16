import argparse
from datetime import datetime, timedelta
import hashlib
import imaplib
import json
import os
from pathlib import Path
import shutil
import yaml

from p7m_decoder import decode_p7m
from pec_classifier import PecClassifier
from pec_parser import extract_pec_bundle
from pec_storage import PecStorage
from scraper import file_sha256


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Legalmail InfoCert Harvester - Parghelia")
    parser.add_argument("--retry-errors", action="store_true", help="Ritenta messaggi in errore")
    parser.add_argument("--days", type=int, default=None, help="Sovrascrive since_days da config")
    args = parser.parse_args()

    with open("config/config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    pec_cfg = cfg["pec"]
    password = os.environ.get(pec_cfg["password_env"], "")
    if not password:
        raise RuntimeError(f"Variabile d'ambiente {pec_cfg['password_env']} non impostata.")

    output_dir = cfg["paths"]["output_dir"]
    storage = PecStorage(pec_cfg["db_path"], output_dir)
    classifier = PecClassifier(
        "config/pec_rules.yaml",
        pec_cfg.get("base_subdir", "10_PEC_Legalmail"),
        cfg["execution"]["max_folder_slug_length"],
    )

    tmp_root = Path(cfg["paths"]["tmp_dir"]) / "pec"
    tmp_root.mkdir(parents=True, exist_ok=True)

    since_days = args.days if args.days is not None else int(pec_cfg.get("since_days", 180))
    search_criteria = "ALL"
    if since_days > 0:
        since_str = (datetime.now() - timedelta(days=since_days)).strftime("%d-%b-%Y")
        search_criteria = f'(SINCE "{since_str}")'

    mail = imaplib.IMAP4_SSL(pec_cfg["host"], int(pec_cfg.get("port", 993)))
    mail.login(pec_cfg["username"], password)

    nuovi = 0
    errori = 0

    for folder in pec_cfg.get("folders", ["INBOX"]):
        typ, _ = mail.select(f'"{folder}"', readonly=True)
        if typ != "OK":
            print(f"[WARN] Cartella IMAP non trovata: {folder}")
            continue

        typ, data = mail.uid("search", None, search_criteria)
        if typ != "OK" or not data or not data[0]:
            continue

        uids = data[0].split()
        print(f"[Legalmail] Cartella {folder}: {len(uids)} messaggi trovati nel periodo.")

        for uid_bytes in uids:
            uid = uid_bytes.decode("utf-8")
            safe_folder = folder.replace("/", "_")
            chiave_pec = f"{safe_folder}_{uid}"
            st = storage.get_status(chiave_pec)
            if st == "OK" or (st is not None and not args.retry_errors):
                continue

            msg_tmp = tmp_root / chiave_pec
            if msg_tmp.exists():
                shutil.rmtree(msg_tmp)

            try:
                typ_f, msg_data = mail.uid("fetch", uid_bytes, "(RFC822)")
                if typ_f != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    raise RuntimeError(f"Fetch IMAP fallito per UID {uid}")

                raw_bytes = msg_data[0][1]
                short_hash = sha256_bytes(raw_bytes)
                meta, attachments = extract_pec_bundle(raw_bytes, msg_tmp)

                tipo_pec = (meta.get("tipo_pec") or "").lower()
                x_ricevuta = (meta.get("x_ricevuta") or "").lower()
                subj_up = (meta["oggetto"] or "").upper()
                is_ricevuta = (
                    bool(x_ricevuta)
                    or (tipo_pec and tipo_pec != "posta-certificata")
                    or subj_up.startswith(("ACCETTAZIONE:", "CONSEGNA:", "AVVISO DI MANCATA CONSEGNA:"))
                )
                if pec_cfg.get("ignore_receipts", True) and is_ricevuta:
                    shutil.rmtree(msg_tmp, ignore_errors=True)
                    continue

                saved_names = []
                for att in attachments:
                    is_p7m = att.name.lower().endswith(".p7m")
                    dec_ok, final_f = decode_p7m(
                        att,
                        cfg["paths"]["openssl_bin"],
                        cfg["execution"]["keep_original_p7m"],
                    )
                    saved_names.append(final_f.name)
                    storage.insert_allegato(
                        {
                            "chiave_pec": chiave_pec,
                            "filename_orig": att.name,
                            "filename_saved": final_f.name,
                            "ext": final_f.suffix.lower(),
                            "sha256": file_sha256(final_f),
                            "size_bytes": final_f.stat().st_size,
                            "is_p7m": is_p7m,
                            "p7m_decoded_ok": dec_ok,
                        }
                    )

                for leftover_p7m in msg_tmp.glob("*.p7m"):
                    decoded_version = leftover_p7m.with_name(leftover_p7m.name[:-4])
                    if decoded_version.exists() and decoded_version.stat().st_size > 0:
                        leftover_p7m.unlink()

                cat = classifier.classify(meta["mittente"], meta["oggetto"], " ".join(saved_names))
                rel_path = classifier.build_rel_path(meta, cat, short_hash)

                meta_record = {
                    **meta,
                    "chiave_pec": chiave_pec,
                    "imap_folder": folder,
                    "categoria_locale": cat,
                    "folder_rel_path": rel_path,
                    "status": "OK",
                    "error_msg": None,
                }
                (msg_tmp / "pec_metadati.json").write_text(
                    json.dumps(meta_record, ensure_ascii=False, indent=2), encoding="utf-8"
                )

                storage.move_to_output(msg_tmp, rel_path)
                storage.upsert_pec(meta_record)
                nuovi += 1
                print(f"[OK] {meta['data_ymd']} | {cat} | {meta['oggetto'][:65]}")

            except Exception as exc:
                errori += 1
                print(f"[ERROR] {chiave_pec}: {exc}")
                storage.upsert_pec(
                    {
                        "chiave_pec": chiave_pec,
                        "imap_folder": folder,
                        "status": "ERROR",
                        "error_msg": str(exc),
                    }
                )

    mail.logout()
    csv_path = storage.export_csv()
    storage.close()
    print(f"\n[Legalmail] Completato: {nuovi} nuove PEC archiviate, {errori} errori. Indice: {csv_path}")


if __name__ == "__main__":
    main()
