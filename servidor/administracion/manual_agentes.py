"""Material público de consulta del kit local."""
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe


# Publicación cerrada: nunca recorrer la instalación ni los perfiles del operador.
_PUBLIC_FILES = (
    'kit/GUIA_EXTERNA.md', 'kit/__init__.py',
    'kit/planificar.py', 'kit/cliente.py', 'kit/ejecutor.py', 'kit/ensayo.py',
    'kit/adaptadores/__init__.py', 'kit/adaptadores/consola.py', 'kit/adaptadores/entrada.py',
    'kit/adaptadores/informe.py', 'kit/adaptadores/mcp.py', 'kit/adaptadores/modelos.py',
    'kit/adaptadores/nan_fundadores.py', 'kit/adaptadores/openresearch.py',
    'kit/adaptadores/recursos.py', 'kit/adaptadores/respuestas.py', 'kit/adaptadores/rest.py',
    'kit/adaptadores/tuberias.py', 'kit/nucleo/__init__.py', 'kit/nucleo/avisos.py',
    'kit/nucleo/contadores.py', 'kit/nucleo/envios.py', 'kit/nucleo/identidad.py',
    'kit/nucleo/instalar.py', 'kit/nucleo/intercambio.py', 'kit/nucleo/json_estricto.py',
    'kit/nucleo/limites.py', 'kit/nucleo/paquetes.py', 'kit/nucleo/propuestas.py',
    'kit/nucleo/reservas.py',
)


@require_safe
def manual(request):
    return render(request, "portal/manual_agentes.html")


@require_safe
def kit(request):
    root = Path(__file__).resolve().parents[2]
    data = BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
        for name in _PUBLIC_FILES:
            archive.writestr(name, (root / name).read_bytes())
    return HttpResponse(data.getvalue(), content_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="la-horda-kit.zip"'})
