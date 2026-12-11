# src/storage.py
import csv
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional


class Storage:
    def __init__(self, db_path: str, output_dir: str):
        self.db_path = Path(db_path)
        self.output_dir = Path(output_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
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
                oggetto TEXT,
                categoria_orig TEXT,
                categoria_locale TEXT,
                ufficio TEXT,
                data_pub_inizio TEXT,
                data_pub_fine TEXT,
                folder_rel_path TEXT,
                status TEXT,
                error_msg TEXT,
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
                created_at TEXT,
                UNIQUE(chiave_atto, filename_saved)
            );

            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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

    def should_skip_auto_run(self, min_hours: float) -> bool:
        cur = self.conn.cursor()
        cur.execute(
            "SELECT ended_at FROM runs WHERE exit_status IN ('OK', 'PARTIAL') ORDER BY id DESC LIMIT 1"
        )
        row = cur.fetchone()
        if not row or not row["ended_at"]:
            return False
        try:
            last_end = datetime.fromisoformat(row["ended_at"])
            elapsed_hours = (datetime.now() - last_end).total_seconds() / 3600.0
            return elapsed_hours < float(min_hours)
        except ValueError:
            return False

    def get_atto_status(self, chiave_atto: str) -> Optional[str]:
        cur = self.conn.cursor()
        cur.execute("SELECT status FROM atti WHERE chiave_atto = ?", (chiave_atto,))
        row = cur.fetchone()
        return row["status"] if row else None

    def upsert_atto(self, atto: Dict[str, Any]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO atti (
                chiave_atto, anno, num_registro, oggetto, categoria_orig,
                categoria_locale, ufficio, data_pub_inizio, data_pub_fine,
                folder_rel_path, status, error_msg, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chiave_atto) DO UPDATE SET
                anno = excluded.anno,
                num_registro = excluded.num_registro,
                oggetto = excluded.oggetto,
                categoria_orig = excluded.categoria_orig,
                categoria_locale = excluded.categoria_locale,
                ufficio = excluded.ufficio,
                data_pub_inizio = excluded.data_pub_inizio,
                data_pub_fine = excluded.data_pub_fine,
                folder_rel_path = excluded.folder_rel_path,
                status = excluded.status,
                error_msg = excluded.error_msg,
                updated_at = excluded.updated_at
            """,
            (
                atto.get("chiave_atto"),
                atto.get("anno"),
                atto.get("num_registro"),
                atto.get("oggetto"),
                atto.get("categoria_orig"),
                atto.get("categoria_locale"),
                atto.get("ufficio"),
                atto.get("data_pub_inizio"),
                atto.get("data_pub_fine"),
                atto.get("folder_rel_path"),
                atto.get("status", "OK"),
                atto.get("error_msg"),
                now,
            ),
        )
        self.conn.commit()

    def insert_allegato(self, item: Dict[str, Any]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO allegati (
                chiave_atto, filename_orig, filename_saved, ext, sha256,
                size_bytes, is_p7m, p7m_decoded_ok, pdf_valid,
                has_selectable_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.get("chiave_atto"),
                item.get("filename_orig"),
                item.get("filename_saved"),
                item.get("ext"),
                item.get("sha256"),
                item.get("size_bytes"),
                int(bool(item.get("is_p7m"))),
                int(bool(item.get("p7m_decoded_ok"))),
                int(bool(item.get("pdf_valid"))),
                int(bool(item.get("has_selectable_text"))),
                now,
            ),
        )
        self.conn.commit()

    def move_to_output(self, src_tmp_dir: Path, folder_rel_path: str) -> Path:
        dest_dir = self.output_dir / folder_rel_path
        dest_dir.mkdir(parents=True, exist_ok=True)
        for item in src_tmp_dir.iterdir():
            target = dest_dir / item.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.move(str(item), str(target))
        if src_tmp_dir.exists():
            shutil.rmtree(src_tmp_dir, ignore_errors=True)
        return dest_dir

    def export_csv(self) -> Path:
        indice_dir = self.output_dir / "_Indice"
        indice_dir.mkdir(parents=True, exist_ok=True)
        csv_path = indice_dir / "atti_albo.csv"
        cur = self.conn.cursor()
        cur.execute(
            """
            SELECT chiave_atto, anno, num_registro, data_pub_inizio, data_pub_fine,
                   categoria_orig, categoria_locale, ufficio, oggetto,
                   folder_rel_path, status, updated_at
            FROM atti
            ORDER BY anno DESC, CAST(num_registro AS INTEGER) DESC
            """
        )
        rows = cur.fetchall()
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(
                [
                    "chiave_atto",
                    "anno",
                    "num_registro",
                    "data_pub_inizio",
                    "data_pub_fine",
                    "categoria_orig",
                    "categoria_locale",
                    "ufficio",
                    "oggetto",
                    "folder_rel_path",
                    "status",
                    "updated_at",
                ]
            )
            for r in rows:
                writer.writerow([r[col] for col in r.keys()])
        return csv_path

    def log_run(self, run_data: Dict[str, Any]) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO runs (
                started_at, ended_at, pages_scanned, atti_seen,
                atti_new, files_downloaded, errors_count, exit_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_data.get("started_at"),
                run_data.get("ended_at"),
                run_data.get("pages_scanned"),
                run_data.get("atti_seen"),
                run_data.get("atti_new"),
                run_data.get("files_downloaded"),
                run_data.get("errors_count"),
                run_data.get("exit_status"),
            ),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
