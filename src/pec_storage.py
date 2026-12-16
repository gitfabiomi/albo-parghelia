import csv
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional


class PecStorage:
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
            CREATE TABLE IF NOT EXISTS messaggi_pec (
                chiave_pec TEXT PRIMARY KEY,
                imap_folder TEXT,
                message_id TEXT,
                identificativo_pec TEXT,
                tipo_pec TEXT,
                data_iso TEXT,
                anno TEXT,
                protocollo TEXT,
                mittente TEXT,
                destinatari TEXT,
                oggetto TEXT,
                categoria_locale TEXT,
                folder_rel_path TEXT,
                status TEXT,
                error_msg TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS allegati_pec (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chiave_pec TEXT,
                filename_orig TEXT,
                filename_saved TEXT,
                ext TEXT,
                sha256 TEXT,
                size_bytes INTEGER,
                is_p7m INTEGER,
                p7m_decoded_ok INTEGER,
                created_at TEXT,
                UNIQUE(chiave_pec, filename_saved)
            );
            """
        )
        self.conn.commit()

    def get_status(self, chiave_pec: str) -> Optional[str]:
        cur = self.conn.cursor()
        cur.execute("SELECT status FROM messaggi_pec WHERE chiave_pec = ?", (chiave_pec,))
        row = cur.fetchone()
        return row["status"] if row else None

    def upsert_pec(self, item: Dict[str, Any]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO messaggi_pec (
                chiave_pec, imap_folder, message_id, identificativo_pec, tipo_pec,
                data_iso, anno, protocollo, mittente, destinatari, oggetto,
                categoria_locale, folder_rel_path, status, error_msg, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chiave_pec) DO UPDATE SET
                status = excluded.status,
                error_msg = excluded.error_msg,
                categoria_locale = excluded.categoria_locale,
                folder_rel_path = excluded.folder_rel_path,
                updated_at = excluded.updated_at
            """,
            (
                item.get("chiave_pec"),
                item.get("imap_folder"),
                item.get("message_id"),
                item.get("identificativo_pec"),
                item.get("tipo_pec"),
                item.get("data_iso"),
                item.get("anno"),
                item.get("protocollo"),
                item.get("mittente"),
                item.get("destinatari"),
                item.get("oggetto"),
                item.get("categoria_locale"),
                item.get("folder_rel_path"),
                item.get("status", "OK"),
                item.get("error_msg"),
                now,
            ),
        )
        self.conn.commit()

    def insert_allegato(self, item: Dict[str, Any]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO allegati_pec (
                chiave_pec, filename_orig, filename_saved, ext, sha256,
                size_bytes, is_p7m, p7m_decoded_ok, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.get("chiave_pec"),
                item.get("filename_orig"),
                item.get("filename_saved"),
                item.get("ext"),
                item.get("sha256"),
                item.get("size_bytes"),
                int(bool(item.get("is_p7m"))),
                int(bool(item.get("p7m_decoded_ok"))),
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
                target.unlink()
            shutil.move(str(item), str(target))
        shutil.rmtree(src_tmp_dir, ignore_errors=True)
        return dest_dir

    def export_csv(self) -> Path:
        indice_dir = self.output_dir / "_Indice"
        indice_dir.mkdir(parents=True, exist_ok=True)
        csv_path = indice_dir / "registro_pec.csv"
        cur = self.conn.cursor()
        cur.execute(
            """
            SELECT m.data_iso, m.imap_folder, m.protocollo, m.mittente, m.destinatari,
                   m.oggetto, m.categoria_locale, m.folder_rel_path,
                   (SELECT COUNT(*) FROM allegati_pec a WHERE a.chiave_pec = m.chiave_pec) AS num_allegati,
                   m.status, COALESCE(m.error_msg, '') AS error_msg
            FROM messaggi_pec m
            ORDER BY m.data_iso DESC
            """
        )
        rows = cur.fetchall()
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(
                [
                    "data_iso",
                    "cartella_imap",
                    "protocollo",
                    "mittente",
                    "destinatari",
                    "oggetto",
                    "categoria_locale",
                    "folder_rel_path",
                    "num_allegati",
                    "status",
                    "error_msg",
                ]
            )
            for r in rows:
                writer.writerow([r[col] for col in r.keys()])
        return csv_path

    def close(self) -> None:
        self.conn.close()
