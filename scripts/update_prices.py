import csv
import hashlib
import io
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PRICES_PATH = Path("prices.json")
META_PATH = Path("metadata.json")
CARDS_PATH = Path("cards.json")
INPUT_CSV = Path("prices_input.csv")

REGEX_CODIGO = re.compile(
    r"\b((?:(?:BT|EX|RB|AD)\d{1,2}-\d{3}|ST\d{1,2}-\d{2}|(?:P|LM)-\d{3}))\b",
    re.IGNORECASE,
)


def escribir_utf8_lf(path: Path, texto: str) -> None:
    path.write_bytes(texto.encode("utf-8"))


def parsear_precio(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return round(float(val), 2) if val >= 0 else None
    limpio = str(val).strip().replace("€", "").replace("$", "").replace(" ", "")
    if not limpio or limpio.lower() in ("-", "n/a", "null", "none"):
        return None
    if "," in limpio and "." in limpio:
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif "," in limpio:
        limpio = limpio.replace(",", ".")
    try:
        num = float(limpio)
        return round(num, 2) if num >= 0 else None
    except ValueError:
        return None


def extraer_codigo(texto_o_fila) -> str | None:
    if isinstance(texto_o_fila, dict):
        for clave in (
            "codigo",
            "code",
            "id",
            "card_code",
            "cardnumber",
            "card_number",
            "name",
            "Name",
        ):
            val = texto_o_fila.get(clave)
            if not val:
                continue
            m = REGEX_CODIGO.search(str(val))
            if m:
                return m.group(1).upper()
        return None
    m = REGEX_CODIGO.search(str(texto_o_fila))
    return m.group(1).upper() if m else None


def fusionar_precio(destino: dict[str, dict], codigo: str, low, avg, trend) -> None:
    low_v = parsear_precio(low)
    avg_v = parsear_precio(avg)
    trend_v = parsear_precio(trend)
    if low_v is None and avg_v is None and trend_v is None:
        return

    prev = destino.get(codigo, {})
    entrada: dict[str, float] = {}
    for campo, nuevo in (("low", low_v), ("avg", avg_v), ("trend", trend_v)):
        ant = prev.get(campo)
        if nuevo is not None and (ant is None or nuevo < ant):
            entrada[campo] = nuevo
        elif ant is not None:
            entrada[campo] = ant
    if entrada:
        destino[codigo] = entrada


def descargar_texto(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "DigiScanner-PriceUpdater/1.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8-sig")


def leer_csv_texto(texto: str) -> dict[str, dict]:
    precios: dict[str, dict] = {}
    muestra = texto[:2048]
    delimitador = ";" if muestra.count(";") > muestra.count(",") else ","
    reader = csv.DictReader(io.StringIO(texto), delimiter=delimitador)
    for fila in reader:
        codigo = extraer_codigo(fila)
        if not codigo:
            continue
        low = fila.get("low") or fila.get("low_eur") or fila.get("Low") or fila.get("Price Low")
        avg = fila.get("avg") or fila.get("avg_eur") or fila.get("AVG") or fila.get("Average")
        trend = (
            fila.get("trend")
            or fila.get("trend_eur")
            or fila.get("Trend")
            or fila.get("Price Trend")
        )
        fusionar_precio(precios, codigo, low, avg, trend)
    return precios


def leer_mapa_productos(texto_json: str) -> dict[str, str]:
    """Construye idProduct -> CODIGO desde un catálogo JSON tipo Cardmarket."""
    data = json.loads(texto_json)
    lista = data.get("products", data) if isinstance(data, dict) else data
    mapa: dict[str, str] = {}
    if isinstance(lista, list):
        for prod in lista:
            if not isinstance(prod, dict):
                continue
            pid = prod.get("idProduct")
            nombre = prod.get("name") or ""
            codigo = extraer_codigo(nombre)
            if pid is not None and codigo:
                mapa[str(pid)] = codigo
    return mapa


def leer_json_texto(texto: str, productos_por_id: dict[str, str] | None = None) -> dict[str, dict]:
    data = json.loads(texto)
    precios: dict[str, dict] = {}

    if isinstance(data, dict) and isinstance(data.get("prices"), dict):
        for cod, vals in data["prices"].items():
            if not isinstance(vals, dict):
                continue
            codigo = extraer_codigo(cod)
            if not codigo:
                continue
            fusionar_precio(
                precios,
                codigo,
                vals.get("low", vals.get("low_eur")),
                vals.get("avg", vals.get("avg_eur")),
                vals.get("trend", vals.get("trend_eur")),
            )
        return precios

    lista = data.get("priceGuides", data) if isinstance(data, dict) else data
    if isinstance(lista, list):
        for item in lista:
            if not isinstance(item, dict):
                continue
            codigo = extraer_codigo(item)
            if not codigo and productos_por_id and item.get("idProduct") is not None:
                codigo = productos_por_id.get(str(item["idProduct"]))
            if not codigo:
                continue
            fusionar_precio(
                precios,
                codigo,
                item.get("low") if item.get("low") is not None else item.get("low_eur"),
                item.get("avg") if item.get("avg") is not None else item.get("avg_eur"),
                item.get("trend") if item.get("trend") is not None else item.get("trend_eur"),
            )
    return precios


def actualizar_metadata(file_hash: str, data_hash: str, total: int, fecha_iso: str) -> None:
    meta = json.loads(META_PATH.read_text(encoding="utf-8")) if META_PATH.exists() else {}
    meta["prices_sha256"] = file_hash
    meta["prices_data_sha256"] = data_hash
    meta["prices_updated_at"] = fecha_iso
    meta["total_precios"] = total
    escribir_utf8_lf(META_PATH, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")


def main() -> None:
    fuente_url = os.environ.get("PRICES_SOURCE_URL", "").strip()
    productos_url = os.environ.get("PRODUCTS_CATALOG_URL", "").strip()
    fuente_nombre = os.environ.get("PRICES_SOURCE_NAME", "cardmarket").strip() or "cardmarket"

    if len(sys.argv) > 1:
        origen = Path(sys.argv[1])
        if not origen.exists():
            print(f"No existe archivo de entrada: {origen}", file=sys.stderr)
            sys.exit(1)
        texto = origen.read_text(encoding="utf-8-sig")
        es_json = origen.suffix.lower() == ".json"
    elif fuente_url:
        texto = descargar_texto(fuente_url)
        es_json = texto.lstrip().startswith(("{", "["))
    elif INPUT_CSV.exists():
        texto = INPUT_CSV.read_text(encoding="utf-8-sig")
        es_json = False
    else:
        print("Sin fuente de precios configurada (ni prices_input.csv ni PRICES_SOURCE_URL); se omite.")
        return

    productos_por_id = None
    if es_json and productos_url:
        productos_por_id = leer_mapa_productos(descargar_texto(productos_url))

    precios = leer_json_texto(texto, productos_por_id) if es_json else leer_csv_texto(texto)
    if not precios:
        print("No se extrajo ningún precio válido de la fuente.", file=sys.stderr)
        sys.exit(1)

    if CARDS_PATH.exists():
        raw_cards = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
        catalogo = raw_cards.get("cartas", raw_cards) if isinstance(raw_cards, dict) else {}
        if isinstance(catalogo, dict) and catalogo:
            precios = {k: v for k, v in precios.items() if k in catalogo}

    if not precios:
        print("Ningún código con precio coincide con cards.json.", file=sys.stderr)
        sys.exit(1)

    precios_ordenados = dict(sorted(precios.items()))
    meta_prev = json.loads(META_PATH.read_text(encoding="utf-8")) if META_PATH.exists() else {}

    cuerpo_estable = json.dumps(precios_ordenados, ensure_ascii=False, sort_keys=True)
    data_hash = hashlib.sha256(cuerpo_estable.encode("utf-8")).hexdigest()

    if data_hash == meta_prev.get("prices_data_sha256") and PRICES_PATH.exists():
        print(f"Sin cambios en precios ({len(precios_ordenados)} cartas).")
        return

    fecha_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "currency": "EUR",
        "source": fuente_nombre,
        "updated_at": fecha_iso,
        "prices": precios_ordenados,
    }
    contenido = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    escribir_utf8_lf(PRICES_PATH, contenido)

    file_hash = hashlib.sha256(contenido.encode("utf-8")).hexdigest()
    actualizar_metadata(file_hash, data_hash, len(precios_ordenados), fecha_iso)
    print(f"prices.json generado ({len(precios_ordenados)} cartas, sha256={file_hash[:12]}...).")


if __name__ == "__main__":
    main()
