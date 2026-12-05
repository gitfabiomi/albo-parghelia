import csv
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional


class Storage:
    def __init__(self, db_path: str, output_dir: str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS atti (
                chiave_atto TEXT PRIMARY KEY,
                anno TEXT,
                num_registro TEXT,
                categoria_orig TEXT,
                categoria_locale TEXT,
                ufficio TEXT,
                oggetto TEXT,
                data_pub_inizio TEXT,
                data_pub_fine TEXT,
                folder_rel_path TEXT,
                status TEXT,
                error_msg TEXT,
                first_seen_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS allegati (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chiave_atto TEXT,
                filename_orig TEXT,
                filename_saved TEXT,
                ext TEXT,
                sha256 TEXT,
                size_bytes INTEGER,
                is_p7m INTEGER,
                p7m_decoded_ok INTEGER,
                pdf_valid INTEGER,
                has_selectable_text INTEGER,
                downloaded_at TEXT,
                FOREIGN KEY(chiave_atto) REFERENCES atti(chiave_atto)
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT,
                ended_at TEXT,
                pages_scanned INTEGER,
                atti_seen INTEGER,
                atti_new INTEGER,
                files_downloaded INTEGER,
                errors_count INTEGER,
                exit_status TEXT
            );
            """
        )
        self.conn.commit()

    def should_skip_auto_run(self, min_hours: int) -> bool:
        cur = self.conn.cursor()
        cur.execute(
            "SELECT ended_at FROM runs WHERE exit_status = 'OK' ORDER BY run_id DESC LIMIT 1"
        )
        row = cur.fetchone()
        if not row or not row["ended_at"]:
            return False
        last_dt = datetime.fromisoformat(row["ended_at"])
        return datetime.now() - last_dt < timedelta(hours=min_hours)

    def get_atto_status(self, chiave_atto: str) -> Optional[str]:
        cur = self.conn.cursor()
        cur.execute("SELECT status FROM atti WHERE chiave_atto = ?", (chiave_atto,))
        row = cur.fetchone()
        return row["status"] if row else None

    def upsert_atto(self, record: Dict[str, Any]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO atti (
                chiave_atto, anno, num_registro, categoria_orig, categoria_locale,
                ufficio, oggetto, data_pub_inizio, data_pub_fine,
                folder_rel_path, status, error_msg, first_seen_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chiave_atto) DO UPDATE SET
                categoria_locale = excluded.categoria_locale,
                folder_rel_path = excluded.folder_rel_path,
                status = excluded.status,
                error_msg = excluded.error_msg,
                updated_at = excluded.updated_at
            """,
            (
                record["chiave_atto"],
                record["anno"],
                record["num_registro"],
                record["categoria_orig"],
                record["categoria_locale"],
                record["ufficio"],
                record["oggetto"],
                record["data_pub_inizio"],
                record["data_pub_fine"],
                record.get("folder_rel_path", ""),
                record["status"],
                record.get("error_msg", ""),
                now,
                now,
            ),
        )
        self.conn.commit()

    def insert_allegato(self, item: Dict[str, Any]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO allegati (
                chiave_atto, filename_orig, filename_saved, ext, sha256,
                size_bytes, is_p7m, p7m_decoded_ok, pdf_valid,
                has_selectable_text, downloaded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["chiave_atto"],
                item["filename_orig"],
                item["filename_saved"],
                item["ext"],
                item["sha256"],
                item["size_bytes"],
                int(item["is_p7m"]),
                int(item["p7m_decoded_ok"]),
                int(item["pdf_valid"]),
                int(item["has_selectable_text"]),
                now,
            ),
        )
        self.conn.commit()

    def log_run(self, stats: Dict[str, Any]) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO runs (
                started_at, ended_at, pages_scanned, atti_seen,
                atti_new, files_downloaded, errors_count, exit_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                stats["started_at"],
                stats["ended_at"],
                stats["pages_scanned"],
                stats["atti_seen"],
                stats["atti_new"],
                stats["files_downloaded"],
                stats["errors_count"],
                stats["exit_status"],
            ),
        )
        self.conn.commit()

    def move_to_output(self, tmp_folder: Path, rel_target: str) -> Path:
        dest = self.output_dir / rel_target
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(tmp_folder), str(dest))
        return dest

    def export_csv(self) -> Path:
        indice_dir = self.output_dir / "_Indice"
        indice_dir.mkdir(parents=True, exist_ok=True)
        csv_path = indice_dir / "catalogo_atti.csv"
        cur = self.conn.cursor()
        cur.execute(
            """
            SELECT anno, num_registro, data_pub_inizio, data_pub_fine,
                   categoria_orig, categoria_locale, ufficio, oggetto,
                   folder_rel_path, status
            FROM atti
            ORDER BY anno DESC, CAST(num_registro AS INTEGER) DESC
            """
        )
        rows = cur.fetchall()
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(
                [
                    "Anno",
                    "N_Registro",
                    "Pub_Inizio",
                    "Pub_Fine",
                    "Categoria_Portale",
                    "Cartella_Locale",
                    "Ufficio",
                    "Oggetto",
                    "Percorso_Relativo",
                    "Stato",
                ]
            )
            for r in rows:
                writer.writerow(list(r))
        return csv_path

    def close(self) -> None:
        self.conn.close()
