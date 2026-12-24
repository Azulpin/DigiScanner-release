import hashlib
import os
import re
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

BANLIST_URL = "https://world.digimoncard.com/rule/restriction_card/"
STATE_PATH = Path(".banlist_page.sha256")
REGEX_CODIGO = re.compile(
    r"\b((?:(?:BT|EX|RB|AD)\d{1,2}-\d{3}|ST\d{1,2}-\d{2}|(?:P|LM)-\d{3}))\b",
    re.IGNORECASE,
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self.partes: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            t = data.strip()
            if t:
                self.partes.append(t)


def main() -> None:
    req = urllib.request.Request(
        BANLIST_URL,
        headers={"User-Agent": "DigiScanner-BanlistMonitor/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    parser = _TextExtractor()
    parser.feed(html)
    codigos = sorted({m.upper() for m in REGEX_CODIGO.findall(" ".join(parser.partes))})
    if not codigos:
        print("Aviso: no se detectaron códigos de carta en la página de banlist (posible render JS).")
        return

    huella = hashlib.sha256("\n".join(codigos).encode("utf-8")).hexdigest()
    prev = STATE_PATH.read_text(encoding="utf-8").strip() if STATE_PATH.exists() else ""

    if huella == prev:
        print(f"Sin cambios en códigos de la banlist ({len(codigos)} códigos detectados).")
        return

    STATE_PATH.write_bytes((huella + "\n").encode("utf-8"))
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    aviso = (
        f"### Cambio detectado en la página oficial de banlist\n\n"
        f"Códigos detectados: **{len(codigos)}**.\n"
        f"Revisa `{BANLIST_URL}` y actualiza `banlist.json` si procede.\n"
    )
    print(aviso)
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(aviso + "\n")
    out_path = os.environ.get("GITHUB_OUTPUT")
    if out_path:
        with open(out_path, "a", encoding="utf-8") as f:
            f.write("banlist_changed=true\n")


if __name__ == "__main__":
    main()
