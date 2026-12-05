import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import shutil
import socket
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
import yaml

from classifier import Classifier
from notifier import send_macos_notification, write_digest
from p7m_decoder import decode_p7m
from pdf_inspector import inspect_pdf
from scraper import HyperSicScraper, file_sha256
from storage import Storage


def setup_logger(log_file: str) -> logging.Logger:
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("albo_parghelia")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        sh = logging.StreamHandler(sys.stdout)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        fh.setFormatter(fmt)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


def is_online(host: str = "servizionline.hspromilaprod.hypersicapp.net") -> bool:
    try:
        socket.create_connection((host, 443), timeout=5).close()
        return True
    except OSError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Albo Pretorio Parghelia Harvester")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza scaricare file")
    parser.add_argument("--limit", type=int, default=0, help="Numero massimo di nuovi atti da scaricare")
    parser.add_argument("--auto", action="store_true", help="Modalità schedulata launchd")
    parser.add_argument("--force", action="store_true", help="Ignora intervallo minimo tra run")
    parser.add_argument("--retry-errors", action="store_true", help="Ritenta anche atti in stato ERROR")
    args = parser.parse_args()

    with open("config/config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    logger = setup_logger(cfg["paths"]["log_file"])
    storage = Storage(cfg["paths"]["db_path"], cfg["paths"]["output_dir"])
    classifier = Classifier("config/rules.yaml", cfg["execution"]["max_folder_slug_length"])
    classifier.ensure_folder_tree(Path(cfg["paths"]["output_dir"]), ["2025", "2026", "2027"])
    started_at = datetime.now().isoformat(timespec="seconds")

    if args.auto and not args.force:
        if storage.should_skip_auto_run(cfg["execution"]["min_hours_between_auto_runs"]):
            logger.info("Run automatica già eseguita di recente: uscita pulita.")
            storage.close()
            return

    if not is_online():
        logger.warning("Rete assente o portale non raggiungibile: uscita pulita (OFFLINE).")
        storage.close()
        return

    scraper = HyperSicScraper(cfg, logger)
    logger.info("Avvio scansione indice Albo Pretorio Parghelia...")

    try:
        pages_scanned, all_atti = scraper.collect_index()
    except Exception as e:
        logger.error(f"Errore durante la scansione indice: {e}")
        storage.close()
        sys.exit(1)

    if len(all_atti) < cfg["execution"]["canary_min_rows"]:
        msg = "Canary check fallito: 0 righe trovate nella tabella Albo. Verificare selettori."
        logger.warning(msg)
        if cfg["execution"]["macos_notification"]:
            send_macos_notification("Albo Parghelia - Attenzione", msg)
        storage.close()
        sys.exit(1)

    logger.info(f"Scansionate {pages_scanned} pagine, trovati {len(all_atti)} atti affissi.")

    da_processare: List[Dict[str, Any]] = []
    for atto in all_atti:
        st = storage.get_atto_status(atto["chiave_atto"])
        if st is None or (args.retry_errors and st != "OK"):
            atto["categoria_locale"] = classifier.classify(atto["categoria_orig"], atto["oggetto"])
            atto["folder_rel_path"] = classifier.build_rel_path(atto, atto["categoria_locale"])
            da_processare.append(atto)

    if args.limit > 0:
        da_processare = da_processare[: args.limit]

    logger.info(f"Atti nuovi da acquisire: {len(da_processare)}")

    if args.dry_run:
        for a in da_processare:
            print(f"[DRY-RUN] Reg.{a['num_registro']} ({a['categoria_orig']}) -> {a['folder_rel_path']}")
        storage.close()
        return

    tmp_root = Path(cfg["paths"]["tmp_dir"])
    tmp_root.mkdir(parents=True, exist_ok=True)
    nuovi_ok: List[Dict[str, Any]] = []
    files_downloaded = 0
    errors_count = 0

    for atto in da_processare:
        chiave = atto["chiave_atto"]
        atto_tmp = tmp_root / chiave
        if atto_tmp.exists():
            shutil.rmtree(atto_tmp)

        logger.info(f"Acquisizione Reg.{atto['num_registro']} - {atto['oggetto'][:60]}...")
        try:
            raw_files = scraper.download_atto_attachments(atto, atto_tmp)
            for raw_f in raw_files:
                is_p7m = raw_f.name.lower().endswith(".p7m")
                dec_ok, final_f = decode_p7m(
                    raw_f,
                    cfg["paths"]["openssl_bin"],
                    cfg["execution"]["keep_original_p7m"],
                )
                pdf_valid, has_text = inspect_pdf(final_f)
                storage.insert_allegato(
                    {
                        "chiave_atto": chiave,
                        "filename_orig": raw_f.name,
                        "filename_saved": final_f.name,
                        "ext": final_f.suffix.lower(),
                        "sha256": file_sha256(final_f),
                        "size_bytes": final_f.stat().st_size,
                        "is_p7m": is_p7m,
                        "p7m_decoded_ok": dec_ok,
                        "pdf_valid": pdf_valid,
                        "has_selectable_text": has_text,
                    }
                )
                files_downloaded += 1

            for leftover_p7m in atto_tmp.glob("*.p7m"):
                leftover_p7m.unlink()
            reg_pad = str(atto["num_registro"]).zfill(4)
            meta_path = atto_tmp / f"Reg{reg_pad}_metadati.json"
            with open(meta_path, "w", encoding="utf-8") as mf:
                json.dump(atto, mf, ensure_ascii=False, indent=2)

            storage.move_to_output(atto_tmp, atto["folder_rel_path"])
            atto["status"] = "OK"
            storage.upsert_atto(atto)
            nuovi_ok.append(atto)

        except Exception as e:
            errors_count += 1
            logger.error(f"Errore su Reg.{atto['num_registro']}: {e}")
            atto["status"] = "ERROR"
            atto["error_msg"] = str(e)
            storage.upsert_atto(atto)

    out_dir = Path(cfg["paths"]["output_dir"])
    storage.export_csv()
    write_digest(out_dir, nuovi_ok)

    ended_at = datetime.now().isoformat(timespec="seconds")
    storage.log_run(
        {
            "started_at": started_at,
            "ended_at": ended_at,
            "pages_scanned": pages_scanned,
            "atti_seen": len(all_atti),
            "atti_new": len(nuovi_ok),
            "files_downloaded": files_downloaded,
            "errors_count": errors_count,
            "exit_status": "OK" if errors_count == 0 else "PARTIAL",
        }
    )

    if cfg["execution"]["macos_notification"] and (nuovi_ok or errors_count > 0):
        send_macos_notification(
            "Albo Pretorio Parghelia",
            f"Scaricati {len(nuovi_ok)} nuovi atti ({files_downloaded} file). Errori: {errors_count}.",
        )

    logger.info(f"Completato: {len(nuovi_ok)} nuovi atti, {files_downloaded} file, {errors_count} errori.")
    storage.close()


if __name__ == "__main__":
    main()
