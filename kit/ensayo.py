"""Distribución ficticia y prueba de instalación local, sin proveedores."""

import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from kit.cliente import TrialClient, preview
from kit.nucleo import identidad
from kit.nucleo.instalar import MANUAL, MODULES, PROFILE, PROTOCOL, encode, private, select_kit
# Compatibilidad con los consumidores de la primera versión del ensayo.
from kit.nucleo.instalar import BASE as BASE, install as install


ROOT = Path(__file__).resolve().parents[1]


def artifacts():
    docs = ROOT / "docs/protocolo"
    catalog = json.loads((docs / "catalogo.json").read_bytes())
    profile = select_kit(catalog, PROFILE)
    files = {name: (ROOT / "kit/adaptadores" / name).read_text(encoding="utf-8") for name in MODULES}
    return {
        catalog["manual_url"]: (docs / "manual.md").read_bytes(),
        catalog["catalog_url"]: encode(catalog),
        catalog["constitution_url"]: encode({"version": catalog["constitution_version"],
                                             "principles": catalog["principles"]}),
        profile["package_url"]: encode({"profile": profile, "files": files}),
    }


def publish(directory, files):
    """El servicio de lectura recibe solo material público, nunca la clave del editor."""
    editor = directory / "editor"
    trust = identidad.keypair(editor)
    manifest_url = MANUAL + ".manifest.json"
    manifest = encode({"protocol_version": PROTOCOL, "manual_url": MANUAL,
                       "artifacts": {name: sha256(blob).hexdigest() for name, blob in files.items()}})
    resources = files | {manifest_url: manifest, manifest_url + ".sig": identidad.sign(editor, manifest)}
    folder = private(directory / "servicio")
    data = {name: b64encode(raw).decode("ascii") for name, raw in resources.items()}
    path = folder / "resources.json"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        pending = Path(tmp) / "publicar"
        pending.write_bytes(encode(data))
        pending.replace(path)
    return folder, trust


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manual", nargs="?", default=MANUAL, help="URL ficticia del manual")
    parser.add_argument("--destino", type=Path, help="carpeta privada para conservar el kit y la identidad")
    parser.add_argument("--agente", help="perfil local. Si se omite, se retoma el último")
    parser.add_argument("--huella", help="exigir una identidad existente con esta huella SHA-256")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="la-horda-kit-") as tmp:
            work = Path(tmp)
            folder, trust = publish(work, artifacts())
            client = TrialClient(args.manual, resources=folder, trust=trust)
            report = client.install(args.destino or work / "instalado", args.agente, expected_agent_id=args.huella)
            print(preview(report))
            if args.destino is None:
                print("\nLa copia temporal se elimina al salir. Usa --destino para conservarla.")
        return 0
    except PermissionError:
        print("Revisa el destino privado y la identidad. Para vincular un perfil anterior "
              "indica --agente y --huella.", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError):
        print("No se completó el ensayo. Revisa el origen, el adaptador, la ruta privada y el servicio local.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
