import hashlib
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://digimoncard.io/api-public/search.php?series=Digimon%20Card%20Game"
CARDS_PATH = Path("cards.json")
META_PATH = Path("metadata.json")
BANLIST_PATH = Path("banlist.json")
MIN_CARTAS_SEGURIDAD = 500


def leer_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def escribir_utf8_lf(path: Path, texto: str) -> None:
    path.write_bytes(texto.encode("utf-8"))


def descargar_api() -> list[dict]:
    req = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "DigiScanner-AutoUpdater/1.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, list):
        raise ValueError("La respuesta de la API no es una lista.")
    return data


def cargar_estado_actual() -> tuple[dict, list, list, dict]:
    parejas: list = []
    grupos: list = []
    cartas_previas: dict = {}
    meta_previa: dict = leer_json(META_PATH, {"version": 0, "sha256": ""})

    if CARDS_PATH.exists():
        raw = leer_json(CARDS_PATH, {})
        if isinstance(raw, dict) and isinstance(raw.get("cartas"), dict):
            cartas_previas = raw["cartas"]
            parejas = raw.get("parejas_prohibidas", [])
            grupos = raw.get("grupos_eleccion", [])
        elif isinstance(raw, dict):
            cartas_previas = raw

    return cartas_previas, parejas, grupos, meta_previa


def inicializar_banlist(cartas_previas: dict, parejas: list, grupos: list) -> None:
    if BANLIST_PATH.exists():
        print(f"{BANLIST_PATH} ya existe; no se sobrescribe.")
        return

    restringidas = {
        codigo: int(datos["max_copias"])
        for codigo, datos in sorted(cartas_previas.items())
        if isinstance(datos, dict)
        and isinstance(datos.get("max_copias"), int)
        and datos["max_copias"] != 4
    }
    banlist = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "max_copias": restringidas,
        "parejas_prohibidas": parejas,
        "grupos_eleccion": grupos,
    }
    escribir_utf8_lf(
        BANLIST_PATH,
        json.dumps(banlist, ensure_ascii=False, indent=2) + "\n",
    )
    print(f"banlist.json inicializado ({len(restringidas)} cartas restringidas).")


def main() -> None:
    cartas_previas, parejas_prev, grupos_prev, meta_previa = cargar_estado_actual()

    if "--init-banlist" in sys.argv:
        inicializar_banlist(cartas_previas, parejas_prev, grupos_prev)
        return

    banlist = leer_json(BANLIST_PATH, None) if BANLIST_PATH.exists() else None
    mapa_banlist: dict = {}
    if isinstance(banlist, dict):
        mapa_banlist = {
            str(k).strip().upper(): int(v)
            for k, v in (banlist.get("max_copias") or {}).items()
            if isinstance(v, int)
        }
        parejas = banlist.get("parejas_prohibidas", parejas_prev)
        grupos = banlist.get("grupos_eleccion", grupos_prev)
    else:
        parejas = parejas_prev
        grupos = grupos_prev

    raw_api = descargar_api()
    if len(raw_api) < MIN_CARTAS_SEGURIDAD:
        print(f"Abortado: solo se recibieron {len(raw_api)} registros.", file=sys.stderr)
        sys.exit(1)

    if cartas_previas and len(raw_api) < int(len(cartas_previas) * 0.9):
        print(
            f"Abortado: bajada anómala ({len(raw_api)} vs {len(cartas_previas)} previas).",
            file=sys.stderr,
        )
        sys.exit(1)

    nuevas_cartas: dict[str, dict] = {}
    for item in raw_api:
        if not isinstance(item, dict):
            continue
        codigo = str(item.get("id") or item.get("cardnumber") or "").strip().upper()
        if not codigo:
            continue

        prev = cartas_previas.get(codigo, {})
        imagen = (
            item.get("image_url")
            or prev.get("imagen")
            or f"https://images.digimoncard.io/images/cards/{codigo}.jpg"
        )

        if banlist is not None:
            max_copias = mapa_banlist.get(codigo, 4)
        else:
            prev_max = prev.get("max_copias")
            max_copias = prev_max if isinstance(prev_max, int) else 4

        nuevas_cartas[codigo] = {
            "nombre": str(item.get("name") or prev.get("nombre") or codigo).strip(),
            "rareza": str(item.get("rarity") or prev.get("rareza") or "").strip(),
            "tipo": str(item.get("type") or prev.get("tipo") or "").strip(),
            "imagen": str(imagen).strip(),
            "max_copias": max_copias,
        }

    for codigo, datos in cartas_previas.items():
        if codigo not in nuevas_cartas:
            copia = dict(datos)
            if banlist is not None:
                copia["max_copias"] = mapa_banlist.get(codigo, 4)
            nuevas_cartas[codigo] = copia

    payload = {
        "cartas": dict(sorted(nuevas_cartas.items())),
        "parejas_prohibidas": parejas,
        "grupos_eleccion": grupos,
    }

    contenido = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    nuevo_hash = hashlib.sha256(contenido.encode("utf-8")).hexdigest()

    if nuevo_hash == meta_previa.get("sha256") and CARDS_PATH.exists():
        print(f"Sin cambios en el catálogo ({len(nuevas_cartas)} cartas).")
        return

    nueva_version = int(meta_previa.get("version", 0)) + 1
    escribir_utf8_lf(CARDS_PATH, contenido)

    meta = dict(meta_previa)
    meta["version"] = nueva_version
    meta["sha256"] = nuevo_hash
    meta["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["total_cartas"] = len(nuevas_cartas)
    escribir_utf8_lf(
        META_PATH,
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
    )
    print(
        f"Catálogo actualizado a v{nueva_version} "
        f"({len(nuevas_cartas)} cartas, sha256={nuevo_hash[:12]}...)."
    )


if __name__ == "__main__":
    main()
