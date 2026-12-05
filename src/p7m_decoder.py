import shutil
import subprocess
from pathlib import Path
from typing import Tuple


def decode_p7m(p7m_path: Path, openssl_bin: str, keep_original: bool = True) -> Tuple[bool, Path]:
    if not p7m_path.name.lower().endswith(".p7m"):
        return True, p7m_path

    openssl = openssl_bin if Path(openssl_bin).exists() else "openssl"
    current = p7m_path

    for _ in range(3):
        if not current.name.lower().endswith(".p7m"):
            break
        out_candidate = current.with_name(current.name[:-4])
        if out_candidate.suffix == "":
            out_candidate = out_candidate.with_suffix(".pdf")

        commands = [
            [openssl, "cms", "-verify", "-noverify", "-in", str(current), "-inform", "DER", "-out", str(out_candidate)],
            [openssl, "cms", "-verify", "-noverify", "-in", str(current), "-inform", "PEM", "-out", str(out_candidate)],
            [openssl, "smime", "-verify", "-noverify", "-in", str(current), "-inform", "DER", "-out", str(out_candidate)],
        ]

        decoded = False
        for cmd in commands:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if res.returncode == 0 and out_candidate.exists() and out_candidate.stat().st_size > 0:
                decoded = True
                break

        if not decoded:
            return False, p7m_path

        if current != p7m_path and current.exists():
            current.unlink()
        current = out_candidate

    if keep_original and p7m_path.exists():
        orig_dir = p7m_path.parent / "_originali_p7m"
        orig_dir.mkdir(exist_ok=True)
        shutil.move(str(p7m_path), str(orig_dir / p7m_path.name))
    elif p7m_path.exists():
        p7m_path.unlink()

    return True, current
