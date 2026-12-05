import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List


def write_digest(output_dir: Path, nuovi_atti: List[Dict[str, Any]]) -> Path:
    now = datetime.now()
    digest_dir = output_dir / "_Indice" / f"digest_{now.strftime('%Y-%m')}"
    digest_dir.mkdir(parents=True, exist_ok=True)
    digest_file = digest_dir / f"{now.strftime('%Y-%m-%d')}.md"

    lines = [
        f"# Albo Pretorio Parghelia – Riepilogo {now.strftime('%d/%m/%Y %H:%M')}",
        "",
        f"Nuovi atti acquisiti in questa sessione: **{len(nuovi_atti)}**",
        "",
    ]

    if not nuovi_atti:
        lines.append("Nessuna nuova pubblicazione rispetto all'ultimo controllo.")
    else:
        by_cat: Dict[str, List[Dict[str, Any]]] = {}
        for a in nuovi_atti:
            by_cat.setdefault(a["categoria_locale"], []).append(a)

        for cat in sorted(by_cat.keys()):
            lines.append(f"## {cat} ({len(by_cat[cat])})")
            for a in by_cat[cat]:
                lines.append(
                    f"- **Reg. {a['num_registro']}** ({a['data_pub_inizio']} → {a['data_pub_fine']}) | *{a['ufficio']}*: {a['oggetto']}"
                )
            lines.append("")

    with open(digest_file, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n---\n\n")

    return digest_file


def send_macos_notification(title: str, message: str) -> None:
    safe_msg = message.replace('"', "'")
    safe_title = title.replace('"', "'")
    subprocess.run(
        ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
