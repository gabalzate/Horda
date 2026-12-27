"""Dependencias compartidas por las copias desechables de Django y MCP."""

from pathlib import Path
from shutil import copyfile


def copy_kit_core(host):
    """Copiar el código común sin instalar el cliente ni heredar su entorno."""
    source = Path(__file__).resolve().parents[1] / "kit"
    target = host / "kit"
    (target / "nucleo").mkdir(parents=True)
    copyfile(source / "__init__.py", target / "__init__.py")
    for module in (source / "nucleo").glob("*.py"):
        copyfile(module, target / "nucleo" / module.name)
