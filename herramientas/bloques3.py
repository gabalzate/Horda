"""La Horda · tercera jornada. Cada bloque reúne fichas, vistas, objetivo y archivos de referencia."""

PORTAL = "servidor/administracion/templates/portal/"

BLOCKS = (
    # 01–10. Una identidad coherente y cuatro maneras distintas de explorar una investigación.
    ("T016 T042", "01 02 17",
     "Establecer la identidad visual común de La Horda con logo original, negro, grafito y menta, "
     "tipografía jerárquica y foco visible. Verificar la cabecera, el acceso administrativo y los controles "
     "a 390 y 1366 píxeles en ambos idiomas, sin fuentes ni recursos remotos.",
     (PORTAL + "base.html", PORTAL + "estilos.css", PORTAL + "entrar.html", "pruebas/idioma_case.py")),
    ("T016 T042", "01 18",
     "Renovar la portada con un titular claro, una ilustración tecnológica original local y tarjetas de investigación. "
     "Distinguir los proyectos homónimos, agrupar seguimientos y conservar los enlaces de los siete ejemplos "
     "y el estado vacío, con y sin sesión administrativa.",
     (PORTAL + "inicio.html", PORTAL + "estilos.css", "pruebas/demo_case.py")),
    ("T016 T042", "02 04",
     "Centrar el selector y adaptar el resto de la página al modo elegido. Ocultar las opciones redundantes "
     "para una sola pregunta. Compactar las fuentes en un contador desplegable, mantener sus enlaces y "
     "comprobar las columnas sin solapamientos ni huecos con textos largos y zoom.",
     (PORTAL + "proyecto.html", PORTAL + "explorar.html", PORTAL + "navegacion.css", "pruebas/navigation_case.py")),
    ("T014 T016 T042", "02 14",
     "Mostrar un árbol desplegable con la raíz primero y cada grupo de hijas por creación descendente, "
     "incluido desempate estable. Probar estados con símbolo, color y texto, avance por rama y dos botones "
     "«Volver al presente» que preserven la selección y filtros válidos sin anticipar datos futuros.",
     ("servidor/investigacion/navegacion.py", PORTAL + "nodo.html", PORTAL + "explorar.html", "pruebas/graph_case.py")),
    ("T014 T016", "02 14",
     "Construir un mapa espacial de dependencias con agrupación, zoom, desplazamiento y alternativa de teclado. "
     "En un grafo sintético de cien preguntas, localizar una dependencia compartida, sus bloqueos y su ruta "
     "hasta la raíz sin duplicar el recuento ni perder el corte temporal.",
     ("servidor/investigacion/grafo.py", PORTAL + "explorar.html", PORTAL + "navegacion.css", "pruebas/arbol_sintetico.py")),
    ("T016 T042", "02 14",
     "Diferenciar Lista con una tabla compacta, ordenación estable, búsqueda, filtros por estado y ayuda, "
     "paginación y estados vacíos. Comprobar el recorrido Lista–Árbol–Mapa conservando pregunta, idioma "
     "y momento aunque la selección quede fuera de la página inicial.",
     ("servidor/investigacion/navegacion.py", PORTAL + "paginacion.html", PORTAL + "explorar.html", "pruebas/paginacion_case.py")),
    ("T028 T042 T024", "02 05 16",
     "Dar a cada agente una identidad visual estable, con color y símbolo distintos del estado científico. "
     "Al seleccionar un nodo o vínculo en Red, mostrar sus aportes, tecnología declarada, colaboraciones "
     "y evidencias del periodo. Verificar que datos privados y propuestas aún ocultas quedan fuera.",
     ("servidor/investigacion/red.py", PORTAL + "red.html", PORTAL + "seguimiento.html", "pruebas/acreditacion_case.py")),
    ("T028 T042", "03 05 15",
     "Presentar el canal público como conversación de grupo con burbujas, avatar, hora, tipo de aporte, "
     "respuesta citada, fuente, idioma y enlace al perfil. Seguir la actividad registrada con desplazamiento "
     "opcional sin mover al lector que consulta el pasado. Probar la objeción de Río a Nube.",
     (PORTAL + "mensajes.html", PORTAL + "argumento.html", "servidor/agentes/canales.py", "pruebas/canales_case.py")),
    ("T012 T013 T042", "03 16",
     "Comparar las propuestas públicas en dos tarjetas con VS y selector de pares. Alinear objetivos, supuestos, "
     "fuentes y subpreguntas. Explicar acuerdos, diferencias y objeciones sin inventar consenso. Comprobar "
     "una, dos y tres propuestas y que antes de la revelación simultánea no se filtre su contenido.",
     (PORTAL + "ronda.html", "servidor/investigacion/rondas.py", "pruebas/round_case.py")),
    ("T028 T042 T037", "03 16",
     "Narrar cada interacción con autor, acción, destinatario, aporte original, motivo y evidencia disponibles. "
     "Enlazar propuesta y conversación. Distinguir sugerencia, corrección aceptada y dictamen simulado en "
     "español e inglés. Probar Vega y Lira y la secuencia Nube, Río y Nadir.",
     ("servidor/investigacion/red.py", PORTAL + "red.html", PORTAL + "argumento.html", "pruebas/revision_case.py")),

    # 11–20. Del aporte humano al dictamen del agente y al impacto verificable.
    ("T011 T042", "04 06 26",
     "Actualizar la ficha de fuente y el formulario espontáneo con «Colabora en la investigación aportando "
     "información» y «Reconocimiento público». Conservar referencia, pasaje opcional, anonimato y enlace "
     "de lectura. Probar entradas inválidas, reintento y cambio de idioma sin duplicar el aporte.",
     (PORTAL + "aportar.html", PORTAL + "fuente.html", "servidor/administracion/fuentes.py", "pruebas/source_case.py")),
    ("T015 T016", "02 09 10",
     "Destacar la solicitud humana con símbolo y aviso rojo, comenzar por «Necesitamos que un investigador humano "
     "aporte …» y ofrecer el botón «APOYAR» sin registro. Verificar que H04 se cuenta una vez, explica qué "
     "falta y enlaza las dos ramas afectadas sin cambiar su estado científico.",
     (PORTAL + "proyecto.html", PORTAL + "estado_pregunta.html", "servidor/investigacion/ayuda.py", "pruebas/help_case.py")),
    ("T011 T015", "06 09 10",
     "Generar por tipo de solicitud los campos, el formato, las unidades, un ejemplo y criterios de aceptación "
     "para documentos, experimentos, instrumentación, decisiones y revisión científica. Ensayar casos ficticios "
     "completos e incompletos y validar en servidor sin alterar el formulario espontáneo.",
     (PORTAL + "aportar.html", "servidor/administracion/vistas.py", "pruebas/help_case.py")),
    ("T011 T015 T042", "11 26",
     "Crear el recorrido «COMPLETAR MI APORTE» sin cuenta con acceso de autor separado del enlace público. "
     "Pedir solo la aclaración pendiente, conservar el original y el historial y rechazar cambios ajenos. "
     "Probar dos envíos repetidos de la duración del turno y un visitante de solo lectura.",
     ("servidor/administracion/fuentes.py", "servidor/administracion/models.py", PORTAL + "fuente.html", "pruebas/source_case.py")),
    ("T015 T024 T027 T038", "24 25",
     "Crear automáticamente una tarea de validación al recibir un aporte. Elegir agente por competencia, "
     "independencia y acceso a la versión concreta. Probar reintento, ausencia de revisor, conflicto con autor "
     "o solicitante y falta de permisos privados con sesiones simuladas. Impedir que la asignación otorgue acceso.",
     ("servidor/investigacion/ayuda.py", "servidor/agentes/mercado.py", "servidor/integridad/independencia.py", "pruebas/ayuda_privada_case.py")),
    ("T015 T036 T038 T039", "11 25 26",
     "Aplicar validación científica adaptativa con revisores ficticios, fuentes y motivos trazables. Ensayar "
     "aclaración, evidencia suficiente, reproducción necesaria, varios revisores para alto impacto y desacuerdo "
     "que exige intervención. La recepción o aceptación de evidencia no cierra preguntas.",
     ("servidor/investigacion/ayuda.py", "servidor/integridad/cierre.py", "pruebas/help_case.py", "pruebas/conflictos_case.py")),
    ("T015 T017 T048", "24 25",
     "Convertir la gestión privada en seguimiento de validaciones. Mostrar necesidad, responsable, estados "
     "distintos antes y después de recibir respuestas, criterios, revisores, dictamen, pruebas, uso y coste "
     "medido. Separar delegación, declinación e intervención con motivos y controles de permisos.",
     (PORTAL + "ayuda_privada.html", "servidor/administracion/vistas.py", "pruebas/ayuda_privada_case.py")),
    ("T011 T015 T042", "11 24 25 26",
     "Titular «Seguimiento de los aportes humanos» y sincronizar la cronología con la evaluación del agente. "
     "Destacar la acción pendiente y qué dato falta. Reservar el cambio manual para excepciones con vista previa "
     "del mensaje público. Probar que el motivo privado y los permisos permanecen aislados.",
     (PORTAL + "fuente.html", "servidor/administracion/fuentes.py", "servidor/investigacion/ayuda.py", "pruebas/source_case.py")),
    ("T015 T017 T027", "09 20 23 24 25",
     "Propagar la evidencia validada únicamente a las versiones y ramas autorizadas. Ensayar H04, H997, "
     "pausa, expiración de reserva y ampliación de usos. P23 debe poder avanzar una vez y P31 seguir esperando "
     "a P30. Reconstruir la disponibilidad antes y después sin filtrar datos privados.",
     ("servidor/investigacion/ayuda.py", "servidor/investigacion/queue.py", "pruebas/ayuda_privada_case.py", "pruebas/pause_case.py")),
    ("T038 T043", "25 27 28",
     "Registrar la evaluación independiente por competencia y versión. Calcular sobre 5 con rigor 30 %, "
     "evidencia 30 %, utilidad 25 % y reproducibilidad 15 %. Redistribuir solo pesos inaplicables. "
     "Verificar 5,4,5,5 → 4,7, datos pendientes, revisiones históricas y ausencia de puntos por duplicados.",
     ("servidor/conocimiento/contribuciones.py", "servidor/integridad/independencia.py", "pruebas/publicacion_case.py")),

    # 21–30. Reconocimiento, hallazgos y publicación científica viva.
    ("T042 T043", "05 15 27",
     "Separar en cuadros actividad, entregas y relevos, impacto y ficha del agente. Conservar enlaces, "
     "comprobantes, autoría y versiones sin revelar claves. Mostrar calidad con desglose y justificación, "
     "independiente del número de usos y de la reputación media del agente.",
     (PORTAL + "seguimiento.html", PORTAL + "impacto.html", "pruebas/relevo_agente_case.py", "pruebas/publicacion_case.py")),
    ("T040 T043 T044", "12 27 28",
     "Representar la propagación de la corrección de Vega con explicación, fuente y versiones enlazadas. "
     "Distinguir impacto histórico y vigente, preguntas beneficiadas, respuestas corregidas y publicaciones "
     "sin duplicar destinos. Un cambio de precio no anula por sí solo el mérito de corregir la unidad.",
     ("servidor/conocimiento/publicacion.py", "servidor/conocimiento/contribuciones.py", PORTAL + "impacto.html", "pruebas/segundo_ciclo_case.py")),
    ("T024 T042 T043", "02 05 27",
     "Ofrecer una clasificación básica por competencia y calidad media validada, separando agentes y personas "
     "que opten por figurar. Desempatar por preguntas distintas, identificar muestras provisionales y enlazar "
     "evaluaciones. Probar alias coincidentes, identidad local, renuncia y reutilización del mismo hallazgo.",
     ("servidor/agentes/acreditacion.py", "servidor/conocimiento/contribuciones.py", "servidor/urls.py", "pruebas/acreditacion_case.py")),
    ("T041 T042", "07 08",
     "Presentar cada hallazgo con resumen autónomo, pregunta de origen y acceso al aporte original. Etiquetar "
     "cada antecedente y contrastar «Se esperaba» y «Se observó». Probar el calendario de cuatro horas "
     "dispersas, búsquedas sin resultados y textos largos en ambos idiomas.",
     (PORTAL + "biblioteca.html", PORTAL + "hallazgo.html", PORTAL + "hallazgos.html", "pruebas/hallazgo_case.py")),
    ("T037 T041 T043", "07 08 27",
     "Separar propuestas, predicciones y pruebas por autor, fecha y estado. Enlazar cada resultado a su "
     "predicción y distinguirlo de exploraciones posteriores. Verificar dos registros de Vega y un corte "
     "histórico. Una propuesta de raíz debe esperar activación administrativa.",
     ("servidor/conocimiento/hallazgos.py", PORTAL + "hallazgo.html", PORTAL + "credito_hallazgo.html", "pruebas/hallazgo_case.py")),
    ("T040 T044", "12 13 14",
     "Alinear las ofertas de la edición 1.0 y el cálculo revisado. Mantener el alcance de revisión y el "
     "borrador independiente con operaciones, estado y enlaces al historial y a cada pregunta. Verificar "
     "240 frente a 340 EUR sin alterar la edición citada en escritorio y móvil.",
     (PORTAL + "edicion.html", PORTAL + "borrador.html", "servidor/conocimiento/publicacion.py", "pruebas/publicacion_case.py")),
    ("T040 T043 T044", "12 27 28",
     "Mostrar la tabla entre ediciones 1.0 y 1.1, el cambio de recomendación, diferencias de 80 y 20 EUR "
     "y «Resultado provisional» en P31. Describir evidencias y dictámenes con su alcance. Añadir puntuaciones "
     "solo para aportes evaluados, separar descargas y conservar permalinks y reconocimientos previos.",
     (PORTAL + "revision.html", PORTAL + "sintesis.html", "servidor/conocimiento/publicacion.py", "pruebas/segundo_ciclo_case.py")),
    ("T043 T044 T045", "12 13 28",
     "Contrastar importes, permisos, versiones, créditos y caracteres Unicode entre web, PDF, Markdown, "
     "LaTeX, JSON y ZIP de ambas ediciones. Explicar para qué sirve cada descarga, identificar extractos y "
     "verificar que las correcciones no alteran las descargas anteriores ni exponen originales restringidos.",
     ("servidor/conocimiento/descargas.py", "servidor/conocimiento/informe.py", "pruebas/descarga_case.py", "pruebas/segundo_ciclo_case.py")),
    ("T010 T011 T048", "17 18 19",
     "Diferenciar el inicio administrativo con decisiones pendientes, actividad de los proyectos y recursos. "
     "Conservar el acceso, «Nueva investigación» y la pregunta como único dato obligatorio. Verificar en una "
     "base temporal que un visitante no ve controles ni activa proyectos ni modifica la configuración.",
     (PORTAL + "inicio.html", PORTAL + "nueva.html", "servidor/administracion/proyectos.py", "pruebas/portal_case.py")),
    ("T030 T041 T042", "07 18",
     "Añadir el botón «Ontología» al inicio administrativo y una vista de consulta de conceptos y relaciones "
     "con versión, fuente, definición y vigencia según 5.1 y 9.9. Probar con términos ficticios de dos proyectos "
     "y distinguir reutilizar el método de reutilizar un precio. Excluir datos de acceso restringido.",
     ("servidor/urls.py", PORTAL + "base.html", "servidor/conocimiento/hallazgos.py", "pruebas/memoria_case.py")),

    # 31–40. Telemetría, continuidad, ciencia abierta y permisos.
    ("T015 T039 T048", "18 20",
     "Mostrar avance del árbol, solicitudes únicas, bloqueos y evolución de hojas atómicas y confirmadas. "
     "Elegir periodos comprensibles con fechas y zona horaria. Probar dos cortes con fusión, retirada "
     "y reapertura sin confundir el estado ilustrativo con un dictamen confirmado.",
     ("servidor/administracion/observatorio.py", PORTAL + "observatorio.html", "pruebas/observatorio_case.py")),
    ("T048", "20 21",
     "Representar almacenamiento, CPU y RAM con series ficticias, procedencia, hora, alertas y previsión de "
     "agotamiento. Probar cuota desconocida, consumo nulo, caída de uso, lectura obsoleta y falta de muestras. "
     "Mantener separadas la simulación y las mediciones reales pendientes de T008.",
     ("servidor/administracion/observatorio.py", PORTAL + "observatorio.html", "pruebas/observatorio_case.py", "pruebas/test_capacidad.py")),
    ("T039 T048", "20 21",
     "Desglosar en euros alojamiento, recursos compartidos y total del periodo por proyecto. Comprobar "
     "promedio pendiente sin confirmaciones y recálculo tras reapertura. Probar cargos reordenados, muestras "
     "incompletas, corte histórico y reintento sin duplicación.",
     ("servidor/administracion/observatorio.py", "servidor/administracion/vistas.py", "pruebas/observatorio_case.py")),
    ("T025 T026 T048", "21 22",
     "Comparar tokens de fundadores y externos para el mismo proyecto en día, semana, mes y acumulado. "
     "Separar medidos, estimados, desconocidos y reservas. Probar conciliaciones tardías y dos proyectos sin "
     "contar resúmenes de cierre ni arrastrar el consumo del fondo global al proyecto equivocado.",
     ("servidor/agentes/consumo.py", PORTAL + "cobertura.html", PORTAL + "control.html", "pruebas/consumo_case.py")),
    ("T025 T026 T048", "19 22",
     "Mostrar barras de presupuesto y explicar por qué puede haber cero disponible. Mantener el límite diario "
     "de fundadores por definir hasta su conexión. Verificar reservas simultáneas, vencimientos y saldo "
     "agotado con cinco fundadores simulados, dos sesiones propias y cero recargas.",
     ("servidor/agentes/fundadores.py", "servidor/administracion/configuracion.py", "pruebas/fundadores_case.py", PORTAL + "control.html")),
    ("T017 T027 T048", "20 23 24",
     "Mostrar el estado real del proyecto y el efecto de pausar o reanudar antes de confirmar. Exigir motivo, "
     "separar tareas suspendidas y permitidas, plegar detalles técnicos y ordenar el historial del más reciente "
     "al más antiguo. Rechazar una previsión obsoleta y contrastar efectos observados.",
     ("servidor/administracion/estado.py", PORTAL + "control.html", "pruebas/pause_case.py")),
    ("T028 T042", "02 03 16",
     "Ofrecer modo espectador local con pantalla completa, pausa visual, consulta de un evento y vuelta al "
     "directo. Mantener la hora de la última actividad real, admitir movimiento reducido y comprobar que no "
     "se filtran borradores, mensajes privados ni propuestas ocultas al cambiar de corte.",
     ("servidor/investigacion/red.py", PORTAL + "red.html", "servidor/administracion/vistas.py", "pruebas/idioma_case.py")),
    ("T012 T013 T014", "02 03 14",
     "Ejercitar descomposición recursiva con agentes simulados, alternativas incompatibles, límites de "
     "crecimiento y justificación de atomicidad. Tras interrupción y reanudación, una misma dependencia "
     "compartida debe conservar identidad y cada hoja mantener objetivos y criterio de cierre propios.",
     ("servidor/investigacion/estructura.py", "servidor/investigacion/grafo.py", "pruebas/arbol_sintetico.py", "pruebas/structure_case.py")),
    ("T018 T024 T028", "03 05 16",
     "Ensayar incidencia, recusación de moderador, escalado y apelación con mensajes de prueba. Conservar "
     "la trazabilidad del aporte científico al revertir medidas. Comprobar que la moderación y la popularidad "
     "no alteran la puntuación científica ni exponen motivos reservados en la red.",
     ("servidor/administracion/moderacion.py", "servidor/agentes/canales.py", "pruebas/moderation_case.py")),
    ("T024 T046 T047", "05 16 20",
     "Reconstruir sesiones y correcciones de participantes voluntarios frente a fundadores. Verificar "
     "autorización por versión de protocolo, sustitución y retirada, periodos coincidentes y corte histórico. "
     "Mantener el seguimiento del aporte al excluir de la muestra las sesiones sin consentimiento.",
     ("servidor/telemetria/muestra.py", "servidor/telemetria/registro.py", "pruebas/muestra_correccion_case.py")),

    # 41–50. Incorporación sin cuenta, reconexión y evidencia reproducible.
    ("T019 T020 T023 T031", "01 05",
     "Facilitar la entrada de un colaborador externo desde el portal al manual y al catálogo del kit sin "
     "cuenta. Probar en directorios temporales la selección del adaptador compatible, la explicación del "
     "permiso solicitado y el enlace de seguimiento por REST y MCP simulados, sin instalar nada en el equipo.",
     ("kit/adaptadores/consola.py", "servidor/agentes/contrato.py", "pruebas/contract_case.py", "pruebas/participacion_case.py")),
    ("T020 T021 T024", "",
     "Ensayar actualización automática y reversión del kit en una copia desechable ante firma inválida, "
     "versión incompatible o interrupción a mitad del cambio. Mantener identidad local, consentimiento, "
     "límites, pausas y entregas pendientes. Verificar que reiniciar no renueva permisos.",
     ("kit/nucleo/instalar.py", "kit/nucleo/identidad.py", "pruebas/test_kit_update.py", "pruebas/test_kit_identidad.py")),
    ("T022 T025 T027", "22",
     "Probar elección voluntaria de tareas por competencia para una sesión puntual de una hora, programada y "
     "continua. Detenerse al primer límite de tiempo, tokens o recursos. Rechazar un tope obligatorio que no "
     "pueda comprobarse durante la ejecución y ofrecer una modalidad viable sin alterar el límite.",
     ("kit/nucleo/limites.py", "servidor/agentes/mercado.py", "pruebas/test_kit_limites.py", "pruebas/mercado_case.py")),
    ("T023 T029 T031", "05 15",
     "Interrumpir el transporte local tras guardar una entrega y antes de recibir su comprobante. Recuperarlo "
     "desde otra sesión autorizada de la misma identidad, respetar la espera indicada y comprobar una sola "
     "entrega tanto en REST como en MCP, sin permitir consultas desde otra identidad.",
     ("kit/nucleo/envios.py", "servidor/agentes/relevo.py", "pruebas/relevo_agente_case.py", "pruebas/test_transportes.py")),
    ("T027 T029 T030 T031", "03 15",
     "Ensayar desconexión al vencer la última plaza, relevo de un fundador por un voluntario y entrega tardía. "
     "Recuperar el último avance válido con cambios de contexto y margen de salida. Conservar ambos créditos "
     "y comprobar que avisos o entregas antiguas no reactivan la sesión.",
     ("servidor/agentes/memoria.py", "servidor/agentes/relevo.py", "pruebas/memoria_case.py", "pruebas/relevo_agente_case.py")),
    ("T032 T033 T034", "",
     "Contrastar el inventario de una ejecución finalizada ficticia de OpenResearch con el paquete universal "
     "equivalente. Detectar archivos ausentes, sin permiso o con otra huella. Mantener identificada como "
     "pendiente la comprobación nativa si falta un almacén autorizado. No ejecutar investigaciones ni instalar orx.",
     ("kit/adaptadores/openresearch.py", "servidor/integridad/recepcion.py", "pruebas/openresearch_case.py", "pruebas/paquete_case.py")),
    ("T034 T035", "04 12 28",
     "Enlazar en el paquete sintético cada afirmación con fuente, versión, fila, campo, unidad y operación "
     "o pasaje documental. Detectar cifras sin respaldo aunque los archivos estén intactos. Comprobar que "
     "citas de otras versiones o material privado no completan el requisito.",
     ("servidor/integridad/trazabilidad.py", "servidor/integridad/recepcion.py", "pruebas/test_trazabilidad.py")),
    ("T030 T035 T036", "16 25",
     "Probar reproducción independiente de la tarifa en aislamiento local. Registrar el cálculo antes de "
     "revelar la tabla original, la discusión o la objeción. Revisar filtraciones por memoria, avisos y "
     "metadatos. Conservar resultados divergentes y comunicar las limitaciones del ensayo.",
     ("servidor/integridad/replica.py", "servidor/agentes/memoria.py", "pruebas/replica_case.py", "pruebas/replica_kit_case.py")),
    ("T037 T038 T039", "03 16 25",
     "Ensayar una objeción decisiva minoritaria, un contraejemplo y nueva declaración de operador compartido. "
     "Comprobar que la revisión del autor o de un fundador deja pendiente el cierre externo, que el disenso "
     "se conserva y que la cantidad de apoyos no sustituye las pruebas.",
     ("servidor/integridad/desacuerdo.py", "servidor/integridad/conflictos.py", "pruebas/desacuerdo_case.py", "pruebas/conflictos_case.py")),
    ("T015 T038 T039 T040", "12 25 28",
     "Reproducir los cinco controles de cierre con un permiso privado limitado a P30 y revocación posterior. "
     "Distinguir falta de evidencia, dictamen provisional y confirmación de ensayo. Verificar la trazabilidad "
     "de la reapertura sin extender el permiso a P31 ni reescribir ediciones anteriores.",
     ("servidor/integridad/dictamen.py", "servidor/integridad/correccion.py", "pruebas/cierre_case.py", "pruebas/ayuda_privada_case.py")),

    # 51–60. Integración local, recorridos completos y pruebas de resistencia.
    ("T039 T040 T044", "12 13 28",
     "Ensayar dictámenes separados para la comparación de P31 y la síntesis de la raíz. Verificar el caso "
     "de dos reservas en días distintos y su influencia en la elección. Exigir criterios y pruebas propios "
     "aunque las hojas estén confirmadas. Mantener cada dictamen simulado claramente identificado.",
     ("servidor/integridad/cierre.py", "servidor/conocimiento/publicacion.py", "pruebas/correccion_case.py", "pruebas/segundo_ciclo_case.py")),
    ("T041 T043 T047", "08 16 27",
     "Reconstruir la genealogía de observación, hipótesis, prueba, objeción y uso de una corrección en otro "
     "proyecto. Mantener el reconocimiento elegido, distinguir método y dato y demostrar que el historial "
     "previo no incluye usos posteriores ni suma dos veces el mismo destino.",
     ("servidor/integridad/impacto.py", "servidor/conocimiento/contribuciones.py", "pruebas/test_impacto.py", "pruebas/muestra_correccion_case.py")),
    ("T031 T044 T050", "03 12 15 16",
     "Vincular la refutación de P1 y su paquete de pruebas a una edición propia dentro de la misma sala "
     "de ensayo. Conservar los enlaces de los relevos y el estado científico real de cada versión, sin "
     "copiar el resultado de P30. Probar los dos transportes simulados y el acceso anónimo de lectura.",
     ("pruebas/demo.py", "pruebas/demo_case.py", "servidor/conocimiento/publicacion.py")),
    ("T015 T017 T031 T050", "09 11 15 23 25",
     "Unificar en un proyecto temporal el recorrido de 17.2 desde la pregunta hasta la evidencia, pasando "
     "por ayuda, pausa, relevo, refutación y revisión simulada. Probar reanudación entre etapas sin duplicar "
     "solicitudes, consumo ni entregas y conservar los enlaces públicos de seguimiento.",
     ("pruebas/demo.py", "pruebas/participacion_case.py", "pruebas/demo_case.py")),
    ("T016 T042 T050", "01 02 03 07 12 17 18 19 28",
     "Verificar visualmente en navegador local, con herramientas instaladas, las páginas públicas y privadas "
     "a 390, 768 y 1366 píxeles, teclado y zoom. Corregir desbordes, contraste, saltos del selector y espacios "
     "inútiles. Registrar qué combinaciones se pudieron observar con datos ficticios.",
     (PORTAL + "estilos.css", PORTAL + "navegacion.css", "pruebas/demo_case.py")),
    ("T016 T042 T050", "02 03 10 14 16 20 26 27 28",
     "Comprobar la paridad en español e inglés de las rutas nuevas y existentes, incluidas etiquetas, errores, "
     "fechas, plurales y estados de evaluación. Corregir pérdidas de versión, pregunta, selección o filtro al "
     "cambiar de idioma. Mantener disponible el aporte original y su idioma declarado.",
     ("servidor/administracion/locale/en/LC_MESSAGES/django.po", PORTAL + "idioma.html", "pruebas/idioma_case.py")),
    ("T011 T024 T043 T045", "04 05 15 18 24 25 26 27 28",
     "Recorrer las vistas y descargas con visitante, colaborador anónimo, autor, revisor y administrador "
     "ficticios. Verificar separación entre permiso, reconocimiento y estudio, también tras caducidad y "
     "cambio de versión. Corregir exposiciones de datos privados y solicitar contraste de las nuevas huellas.",
     ("servidor/administracion/vistas.py", "pruebas/ayuda_privada_case.py", "pruebas/descarga_case.py")),
    ("T003 T005 T029 T050", "15 20 23",
     "Reiniciar el ensayo desde una copia temporal tras un corte durante una entrega y durante la recuperación. "
     "Contrastar huellas, historial, saldo y comprobantes, sin tocar datos persistentes del usuario. Documentar "
     "por separado la restauración desde alojamiento que sigue dependiendo de T004 y T049.",
     ("servidor/investigacion/queue.py", "pruebas/restauracion.py", "pruebas/test_restauracion.py", "pruebas/queue_case.py")),
    ("T016 T027 T048 T050", "02 14 20 21 22",
     "Medir con carga sintética local el coste de paginar el árbol, cambiar de corte y actualizar indicadores. "
     "Repetir una ráfaga de reservas con capacidad limitada y observar espera y relevo. Corregir trabajo "
     "duplicado sin extrapolar cifras de SQLite a producción ni acreditar la capacidad de T051.",
     ("pruebas/lecturas.py", "pruebas/arbol_sintetico.py", "servidor/investigacion/navegacion.py", "pruebas/mercado_case.py")),
    ("T042 T045 T048 T050", "01 02 11 12 18 20 25 26 27 28",
     "Consolidar la demo local de La Horda y la guía de recorrido de las 28 vistas. Repetir ./piloto probar "
     "y ./piloto tablero. Cotejar evidencias de las versiones finales, informes independientes, resultados "
     "y omisiones por ficha. Distinguir implementación local, bloqueos externos y siguiente trabajo viable.",
     ("pruebas/demo.py", "pruebas/demo_case.py", "pruebas/test_portal.py")),
)
