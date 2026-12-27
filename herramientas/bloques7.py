"""La Horda · decisiones de las 28 vistas, en orden de integración."""
from herramientas.bloques6 import PREFIX

DIRS = {**PREFIX, "s": "servidor/", "g": "servidor/agentes/", "k": "kit/",
        "d": "servidor/integridad/"}


def block(tasks, views, goal, paths):
    return tasks, views, goal, tuple(DIRS[d] + p for d, p in
                                     (item.split("/", 1) for item in paths.split()))


BLOCKS = (
    # El primer bloque es de Astra. Opus comienza la segunda vista de trabajo en paralelo.
    block("T016 T042", "01", "Separar la demo pública de los escenarios de regresión. Segundo tema «Laboratorio de metabolómica no dirigida de bajo costo» con preguntas e indicadores propios. Conservar salas y tarifas solo en pruebas. Sin activar investigación ni importar datos reales.",
          "t/demo.py t/demo_case.py a/temas.py p/inicio.html t/revision_publica.py t/revision_publica_case.py"),
    block("T016 T042", "01 02", "Mantener la identidad. Separar ayuda y filtro, dirigir una o varias solicitudes, explicar el avance o planificación, distinguir títulos idénticos por alcance y relegar identificadores.",
          "p/inicio.html p/avance_portada.html a/temas.py p/estilos.css t/temas_case.py t/identidad_visual.py"),
    block("T040 T044 T045", "12 28", "Tabla comparativa en 1.1. Destacar el cambio de oferta más económica, precio por turno frente al efectivo, resultado provisional, evidencias descriptivas y descargas separadas con inventario y enlace a CSV históricos.",
          "p/revision.html p/edicion.css p/evidencias_edicion.html p/enlaces_evidencia.html t/segundo_ciclo_case.py t/edicion_visual.py"),
    block("T039 T040 T044", "12 28", "Separar dictamen, publicación y vigencia actual. Mostrar fuera del texto citado la objeción y la pérdida posterior de confirmación, incluso con entrada directa. Preservar archivos, créditos y síntesis histórica.",
          "a/vistas.py c/publicacion.py p/edicion.html p/revision.html d/dictamen.py t/segundo_ciclo_case.py"),
    block("T038 T042 T043", "27", "Impacto a ancho completo, usos históricos frente a dictámenes vigentes. Mostrar puntos y pesos efectivos, abrir evaluación citada y explicar cambios por competencia. Evitar doble crédito.",
          "p/impacto.html p/desglose.html p/seguimiento.html p/canal.css c/valoracion.py t/valoracion_case.py"),
    block("T040 T044", "13", "Borrador desde la primera pregunta pública. Tras otra edición, actualizar cada estado y separar el antecedente de la situación actual. Dos tarjetas, importes alineados y enlaces estables. Adaptar la prueba del antiguo 404.",
          "p/borrador.html a/vistas.py c/publicacion.py p/edicion.css t/publicacion_case.py t/segundo_ciclo_case.py"),
    block("T025 T026 T048", "22", "Resolver solapamiento de participación externa y cobertura de tokens. Comparar orígenes por periodo, vigencia del fondo y reservas. Distinguir renovación, medición y conciliación. Tarjetas móviles. No fijar cuotas.",
          "p/cobertura.html p/control.html g/consumo.py g/fundadores.py t/consumo_case.py t/fundadores_case.py"),
    block("T014 T015 T048", "20", "Aplicar la maqueta 20-propuesta.html. Cajas de avance, cambio de alcance y bloqueos por causa con efectos por rama, curvas, fechas, hitos y enlaces al corte. Preservar periodo, idioma y acceso al presente.",
          "p/observatorio.html a/observatorio.py a/vistas.py p/control.html t/observatorio_case.py t/navigation_case.py"),
    block("T008 T048", "21", "Reorganizar las tarjetas de MCP. CPU, RAM y almacenamiento con fuente, periodo e historial cuando haya datos. Euros, gasto parcial y causa del promedio ausente. Cuota desconocida distinta de cero. Solo ensayo local.",
          "p/observatorio.html a/observatorio.py p/estilos.css t/observatorio_case.py"),
    block("T010 T011 T048", "17 18", "Inicio administrativo diferenciado, decisiones frente a seguimiento automático, resumen y actividad de 24 horas. Gestionar por tarjeta y contabilizar el fondo común una vez. Conservar acceso 17 y portada del visitante.",
          "p/inicio.html p/base.html a/vistas.py a/observatorio.py t/demo_case.py t/portal_case.py"),
    block("T010 T016 T042", "19", "Tema opcional existente, nuevo o sin clasificar. Conservar pregunta y contexto al cambiar idioma, incluso con errores. Resumen legible antes de activar en móvil, JSON opcional. Sin exigir más que la pregunta.",
          "p/nueva.html a/vistas.py a/proyectos.py a/temas.py t/portal_case.py t/temas_case.py"),
    block("T030 T041 T048", "18", "Acceso administrativo a Ontología y consulta compartida de conceptos, definiciones, relaciones, procedencia, versión, vigencia y preguntas. Usar datos trazables o estado vacío. Sin exponer material privado ni modificar la biblioteca.",
          "p/base.html s/urls.py a/vistas.py c/hallazgos.py g/memoria.py t/memoria_case.py"),
    block("T016 T015 T042", "02", "Distinguir ayuda de rutas, destacar el número de ramas afectadas y qué dependencias se desbloquean. Reducir cabecera móvil sin perder filtros, corte ni navegación.",
          "p/proyecto.html p/explorar.html p/navegacion.css i/navegacion.py t/navigation_case.py t/mapa_case.py"),
    block("T016 T028 T042", "02", "Mapa general de grupos conectados. Acercamiento hasta agente, conversación y aporte conservando lista, filtros y momento. Probar alias repetidos e integrantes aislados.",
          "p/red.html p/comunidades.html i/red.py p/explorar.js t/comunidades_case.py t/red_visual.py"),
    block("T012 T037 T042", "03", "Objetar método o cálculo. Mostrar por objeción estado, respuesta, responsable, evidencia, justificación y efecto. Conservar reserva hasta revelación y no inferir decisiones ausentes.",
          "p/mensajes.html p/argumento.html g/canales.py i/rondas.py t/canales_case.py t/round_case.py"),
    block("T012 T013 T042", "03", "Síntesis del debate con elementos de cada propuesta, acuerdos, disensos, evidencia decisiva, próximo paso y convergencia respaldada por revisiones independientes. Mantener Sin evaluar si falta fundamento.",
          "p/ronda.html p/comentarios_ronda.html i/rondas.py p/ronda.css t/round_case.py t/ronda_visual.py"),
    block("T011 T042", "04", "Distinguir documento, descripción, emisor y agente. Resumir dato, vigencia, verificación y usos. Señalar referencias antiguas sin enlace y comparar fuentes relacionadas sin cruzar permisos.",
          "p/fuente.html p/original_aporte.html a/fuentes.py a/vistas.py t/source_case.py t/fuentes_visual.py"),
    block("T011 T015 T042", "06 10", "Enlace obligatorio accesible, Publicar mi aporte, seguimiento y revisión posterior. Consentimiento opcional desmarcado, correo privado separado del reconocimiento, anonimato y retirada. Solo datos ficticios y sin envíos.",
          "p/aportar.html p/aportar.js a/fuentes.py a/vistas.py t/source_case.py t/formularios_visual.js"),
    block("T011 T019 T031", "06 10", "Extender el consentimiento voluntario al kit al conectar un agente externo. Compatibilidad sin cuenta ni correo. Probar privacidad y retirada con direcciones ficticias, sin envíos ni servicios.",
          "k/adaptadores/consola.py k/nucleo/identidad.py g/participacion.py g/contrato.py t/participacion_case.py t/contract_case.py"),
    block("T015 T042", "09 10", "Precisar unidades y documento solicitado, contexto según unidad, guardar un borrador por unidad y enviar únicamente el activo. Antes de APOYAR explicar qué será posible tras validar y autorizar.",
          "p/solicitud.html p/efecto_ayuda.html p/aportar.html p/aportar.js t/validacion_aportes_case.py t/formularios_visual.js"),
    block("T011 T015 T042", "11", "Aclaración sin valor precargado con la discrepancia junto al campo. Tras autorización, explicar efectos por rama y enlazar el título del hallazgo solo si hubo uso efectivo.",
          "p/fuente.html a/fuentes.py i/ayuda.py a/vistas.py t/revision_aportes_case.py t/source_case.py"),
    block("T011 T015 T042", "26", "Último aviso y responsable, instrucciones por sesión. Preparar y editar mensaje con destino y caducidad. Recuperar solo texto público, comprobar vigencia y exigir otra confirmación. Conservar dictamen y motivo privado.",
          "p/fuente.html a/fuentes.py a/vistas.py t/source_case.py"),
    block("T015 T048", "24", "Tiempo de espera, responsable y declinación. Distinguir coordinación y verificación, gestiones y dictámenes. Explicar dependencia por rama y recuperar el motivo tras un cambio concurrente si procede.",
          "p/ayuda_privada.html a/vistas.py i/ayuda.py t/ayuda_privada_case.py"),
    block("T011 T015 T048", "25", "Aclaración privada versionada con permisos de la versión nueva. Diferenciar asignación, revisión independiente y usos autorizados por rama. Ante intervención, prueba pendiente y responsable. Probar aislamiento.",
          "p/ayuda_privada.html i/asignacion_aportes.py i/ayuda.py a/vistas.py t/ayuda_privada_case.py t/revision_aportes_case.py"),
    block("T017 T048", "23", "Pausa y reanudación enlazadas. Separar efectos, explicar cambios entre previsión y confirmación, recuperar motivo cuando corresponda. Distinguir acciones actuales de la consulta histórica y finalización.",
          "p/control.html a/estado.py a/vistas.py t/pause_case.py"),
    block("T014 T016", "14", "Titular cada movimiento y enlazar causa. Identificar corte histórico de solo lectura, mantener ambos accesos al presente y diferenciar el estado de la pregunta del resultado.",
          "p/proyecto.html p/estado_pregunta.html i/history.py i/navegacion.py t/history_case.py t/navigation_case.py"),
    block("T041 T042", "07 08", "Fecha y estado exploratorio, actividad registrada separada del dictamen. Aclarar el resultado 49 con el aporte 43 sin sustituir la voz de Vega. Respetar los tres descartes de 07 y 08.",
          "p/biblioteca.html p/hallazgos.html p/hallazgo.html p/periodo_hallazgo.html c/hallazgos.py t/hallazgo_case.py"),
    block("T028 T029 T043", "05 15", "Seguimiento personal del aporte y efecto con dictamen. Separar cita, aceptación, incorporación y carácter determinante. Explicar una vez el relevo, numerar las versiones por aporte y mantener privado el avance.",
          "p/seguimiento.html p/mensajes.html g/relevo.py g/canales.py t/relevo_agente_case.py t/canales_case.py"),
    block("T012 T037 T042", "16", "Separar propuesta de Lira y sugerencia de Vega. Destacar decisión simulada y tarifa pendiente de comprobación, conservando evidencia, autor, periodo, enlaces y cifra junto a unidad.",
          "p/detalle_argumento.html p/interaccion.html p/red.html i/red.py t/revision_case.py t/idioma_case.py"),
    block("T042 T044 T048", "01 02 06 10 12 17 18 20 22 27 28", "Recorrer la integración pública y privada ES/EN con datos ficticios. Corregir regresiones y traducciones. Preparar acceso reproducible a las vistas actualizadas sin sustituir los visores históricos.",
          "p/base.html p/estilos.css t/idioma_case.py t/identidad_visual.py t/demo_case.py t/test_portal.py"),
)

# Astra conserva las rutas nuevas, contratos, permisos y decisiones de integración.
EDITORS = tuple(i for i in range(1, len(BLOCKS)+1) if i not in (1, 4, 12, 19, 24, 30))
PRIORITY = (4, 24, 18, 19, 22, 7, 8, 12, 3, 1, 30)
