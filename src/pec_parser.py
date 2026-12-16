import email
from email import policy
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Tuple


def decode_mime_str(val: str) -> str:
    if not val:
        return ""
    try:
        return str(make_header(decode_header(val))).strip()
    except Exception:
        return val.strip()


def sanitize_filename(name: str, fallback: str = "allegato.bin") -> str:
    clean = decode_mime_str(name)
    clean = Path(clean).name
    clean = re.sub(r'[\\/*?:"<>|\r\n]+', "_", clean).strip()
    return clean or fallback


def parse_daticert(xml_bytes: bytes) -> Dict[str, str]:
    info: Dict[str, str] = {}
    try:
        root = ET.fromstring(xml_bytes)
        info["tipo_pec"] = root.attrib.get("tipo", "")
        for tag in ("mittente", "oggetto", "identificativo", "gestore-emittente", "data", "ora"):
            el = root.find(f".//{tag}")
            if el is not None and el.text:
                info[tag.replace("-", "_")] = el.text.strip()
        dests = [el.text.strip() for el in root.findall(".//destinatari") if el.text]
        if dests:
            info["destinatari"] = ", ".join(dests)
    except Exception:
        pass
    return info


def extract_pec_bundle(raw_eml_bytes: bytes, dest_dir: Path) -> Tuple[Dict[str, Any], List[Path]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    outer_msg = email.message_from_bytes(raw_eml_bytes, policy=policy.default)

    outer_subject = decode_mime_str(outer_msg.get("Subject", ""))
    outer_from = decode_mime_str(outer_msg.get("From", ""))
    outer_to = decode_mime_str(outer_msg.get("To", ""))
    outer_date_raw = outer_msg.get("Date", "")
    message_id = (outer_msg.get("Message-ID") or "").strip()
    outer_ricevuta = (outer_msg.get("X-Ricevuta") or "").strip().lower()
    outer_trasporto = (outer_msg.get("X-Trasporto") or "").strip().lower()

    try:
        dt = parsedate_to_datetime(outer_date_raw)
        iso_datetime = dt.isoformat(timespec="seconds")
        date_ymd = dt.strftime("%Y-%m-%d")
        year_str = dt.strftime("%Y")
    except Exception:
        iso_datetime = outer_date_raw
        date_ymd = "0000-00-00"
        year_str = "2026"

    daticert_info: Dict[str, str] = {}
    inner_eml_bytes: bytes | None = None

    for part in outer_msg.walk():
        fname = sanitize_filename(part.get_filename() or "", "")
        ctype = part.get_content_type()
        if fname.lower() == "daticert.xml":
            payload = part.get_payload(decode=True)
            if payload:
                daticert_info = parse_daticert(payload)
                (dest_dir / "daticert.xml").write_bytes(payload)
        elif fname.lower() == "postacert.eml" or ctype == "message/rfc822":
            if ctype == "message/rfc822":
                sub_msgs = part.get_payload()
                if isinstance(sub_msgs, list) and sub_msgs:
                    inner_eml_bytes = sub_msgs[0].as_bytes()
            else:
                inner_eml_bytes = part.get_payload(decode=True)

    target_msg = email.message_from_bytes(inner_eml_bytes, policy=policy.default) if inner_eml_bytes else outer_msg
    if inner_eml_bytes:
        (dest_dir / "postacert.eml").write_bytes(inner_eml_bytes)
    else:
        (dest_dir / "messaggio_originale.eml").write_bytes(raw_eml_bytes)

    real_subject = daticert_info.get("oggetto") or decode_mime_str(target_msg.get("Subject", "")) or outer_subject
    real_from = daticert_info.get("mittente") or decode_mime_str(target_msg.get("From", "")) or outer_from
    real_to = daticert_info.get("destinatari") or decode_mime_str(target_msg.get("To", "")) or outer_to

    body_parts: List[str] = []
    saved_attachments: List[Path] = []
    att_idx = 0

    for part in target_msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disp = (part.get("Content-Disposition") or "").lower()
        raw_name = part.get_filename()

        if raw_name or "attachment" in disp:
            fname = sanitize_filename(raw_name or f"allegato_{att_idx + 1}.bin")
            if fname.lower() in {"daticert.xml", "smime.p7s", "segnatura.xml"}:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            att_idx += 1
            out_path = dest_dir / f"{str(att_idx).zfill(2)}_{fname}"
            out_path.write_bytes(payload)
            saved_attachments.append(out_path)
        elif ctype == "text/plain" and not body_parts:
            try:
                body_parts.append(part.get_content())
            except Exception:
                payload = part.get_payload(decode=True)
                if payload:
                    body_parts.append(payload.decode("utf-8", errors="replace"))

    body_text = "\n".join(body_parts).strip()
    if body_text:
        (dest_dir / "testo_messaggio.txt").write_text(body_text, encoding="utf-8")

    m_prot = re.search(r"\bprot(?:ocollo)?\.?\s*(?:n\.?\s*)?0*(\d{1,7})\b", real_subject, re.IGNORECASE)
    protocollo = m_prot.group(1) if m_prot else ""

    meta = {
        "message_id": message_id,
        "identificativo_pec": daticert_info.get("identificativo", ""),
        "tipo_pec": daticert_info.get("tipo_pec", "posta-certificata"),
        "x_ricevuta": outer_ricevuta,
        "x_trasporto": outer_trasporto,
        "data_iso": iso_datetime,
        "data_ymd": date_ymd,
        "anno": year_str,
        "mittente": real_from,
        "destinatari": real_to,
        "oggetto": real_subject,
        "protocollo": protocollo,
        "corpo_anteprima": body_text[:1000],
    }
    return meta, saved_attachments
