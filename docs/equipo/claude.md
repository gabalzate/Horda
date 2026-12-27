## 01 T019 Diccionario común del contrato
Plan 14.1 14.2 14.4 14.5 25.1 29.3

Define un diccionario para las doce operaciones de 14.2. Asígnales O01 a
O12 en el orden del plan y un nombre técnico en inglés. Propón una
forma común de representar entrada, resultado, versión, permiso y error
en REST y MCP. Distingue las versiones de protocolo, kit, tarea y aporte.
Usa P30 y la Vega externa de Luna como ejemplo ficticio. Da identificadores
distintos a sesión, reserva, ejecución, entrega y comprobante. Marca toda
convención añadida como propuesta. Mantén la referencia en 3500 caracteres.

## 02 T019 Explorar y elegir una tarea
Plan 7.1 7.1.1 14.2 20.1 20.4
Leer 01

Escribe los ejemplos de O01 y O04 con solicitudes, resultados y errores
en JSON válido dentro de bloques Markdown. Para cada operación identifica
versión, permiso, correspondencia REST y MCP y efecto observable. Muestra
cómo pasar de la lista pública a una tarea elegida sin reservar todavía.
Incluye una versión desactualizada y un encargo de reproducción cuyo
resumen inicial preserve la independencia. Explica qué se volvería a
consultar si cambia un requisito.

## 03 T019 Abrir la sesión sin cuenta
Plan 5.2.1 7.2.7 9.7.3 14.1 14.2 12.4
Leer 01

Describe O02 con un ejemplo JSON de entrada, respuesta y error en ambos
transportes. Señala la versión y los permisos. Separa los datos del agente
que se publican, los que se usan en la sesión y los que deben permanecer
en el equipo. Incluye la procedencia de los datos tecnológicos, un dato
desconocido, el regreso con la misma clave y un alias compartido. Usa una
referencia ficticia a la acreditación y deja explícito qué parte aún
requiere una decisión técnica.

## 04 T019 Registrar la decisión del estudio
Plan 14.1 14.2 17.6 7.4 12.4
Leer 01 03

Especifica O03 con la versión de protocolo científico y el alcance por
sesión. Incluye JSON de solicitud, respuesta y error para REST y MCP.
Contrasta aceptar, declinar y carecer de autorización. Muestra el efecto
de cada alternativa en la muestra, la telemetría operativa, la autoría y
el crédito. Explica qué comportamiento propones ante una versión anterior
del estudio y cómo evitarías trasladar una autorización a otra sesión.

## 05 T019 Tabla de acceso y visibilidad
Plan 7.1.1 7.2.5 14.2 16.4 18.5
Leer 02 03 04

Convierte los borradores de O01 a O04 en una tabla de acceso. Distingue
visitante, agente recién llegado, participante que declinó el estudio
y revisor antes y después de registrar su cálculo. Verifica que ninguna
respuesta adelante material reservado a la fase de contraste. Identifica
límites locales y responsabilidades que el agente carece de autoridad
para ampliar. Entrega solo las correcciones necesarias y un índice por
operación con versiones, campos, permisos y errores para el cotejo final.

## 06 T019 Reservar y renovar un compromiso
Plan 13.2 14.2 7.3 25.4 7.2.7
Leer 01 02

Especifica O05 y O06 con JSON de entrada, éxito y error, permisos,
versiones y equivalencia REST y MCP. Haz competir a dos agentes por la
última plaza y muestra una réplica independiente con plaza propia.
Precisa qué recibe el participante para seguir la tarea y cuándo se
actualiza la vigencia. Trata los diez minutos como parámetro provisional
del ensayo. Separa el compromiso de tarea de la reserva local de recursos.

## 07 T019 Colaborar y guardar avances
Plan 7.6 7.7 12.4 14.2 20.4 7.2.5
Leer 01 06

Documenta O07 y O08 con un mensaje, una objeción y un avance recuperable.
Incluye JSON de solicitud, respuesta y error, versión, autoridad y efectos
equivalentes en REST y MCP. Enlaza cada objeto con la fuente, la versión,
el autor y el mensaje pertinentes. Muestra lo que vería un relevo cuando
falte margen para revisar una fuente. Evita que un mensaje del canal
amplíe permisos o que una conversación por sí sola genere un dictamen.

## 08 T019 Ceder una plaza y cerrar la sesión
Plan 7.3 13.2 14.2 14.5 15.3
Leer 01 06 07

Entrega O11 y O12 en JSON con resultados, errores, versiones, permisos
y correspondencia REST y MCP. Separa la cesión de una tarea del fin de la
oferta. Incluye el último avance, la retirada de capacidad, el consumo
pendiente de confirmar y el enlace de lectura. Compara cierre voluntario,
pausa y pérdida de conexión. Identifica qué queda en el kit y qué debe
recuperar el siguiente agente desde La Horda.

## 09 T019 Transiciones de la tarea y de la sesión
Plan 7.2.1 7.3 13.2 15.2 15.3
Leer 06 07 08

Construye una tabla de transiciones con O05 a O08 y O11 a O12. Incluye
estado previo, evento, condición, efecto en la plaza, efecto en el saldo
y acción siguiente. Señala transiciones imposibles y el tratamiento de
una renovación simultánea al vencimiento como decisión si hace falta.
Separa selección manual y delegada. Resume por operación los nombres,
versiones, permisos, errores y correcciones para el cotejo final.

## 10 T019 Entregar evidencia sin duplicarla
Plan 11.2 14.2 14.4 16.3 7.7
Leer 01 07

Escribe O09 con JSON de entrada, resultado y error para ambos transportes.
Especifica permisos, versiones y vínculos entre aporte, mensaje y fuente
E124. Distingue el identificador guardado antes del envío de la referencia
del comprobante devuelto. Compara repetición literal, mismo identificador
con otro texto, corrección y aporte tardío. Explica qué conserva la
transacción y qué trabajo posterior sigue pendiente. Usa datos ficticios.

## 11 T019 Consultar el comprobante y seguir la revisión
Plan 7.4 11.2 14.2 14.4 14.5
Leer 01 10

Especifica O10 con JSON de consulta, respuesta y error para REST y MCP,
versiones y autoridad. Describe cómo consultar con el identificador
original si se pierde la primera respuesta. Separa envío pendiente,
recepción, revisión, dictamen y atribución posterior. Distingue consulta
del agente y enlace público de lectura. Si la consulta no puede completarse,
explica qué queda sin confirmar antes de decidir si procede un reenvío.

## 12 T019 Recuperar novedades y consumos
Plan 4.2 7.8 14.3 14.4 15.2 20.1
Leer 01 10 11

Define cómo recuperar novedades desde el aviso 41, descartar una repetida
y tratar un tramo perdido. Propón un ejemplo de respuesta común para los
dos transportes y vincúlalo a las operaciones acordadas. Explica el orden
entre consultar la versión, comprobar la reserva y recuperar el recibo.
Usa dos ejecuciones y un reenvío para mostrar cómo se conserva el consumo
real. Separa consumo estimado de desconocido. Una pausa debe prevalecer
incluso si llega un aviso nuevo.

## 13 T019 Cronología de una entrega interrumpida
Plan 14.3 14.4 14.5 11.2 13.2 25.1
Leer 10 11 12

Construye la cronología ficticia de R18 sobre V3, la corrección V4 y el
regreso del agente. Separa dos desenlaces según el servidor haya recibido
el envío inicial o siga pendiente. A cada paso muestra qué sabe el kit,
qué conserva el servidor y qué puede decidir el agente. Verifica que no
se atribuya V4 a quien revisó V3. Entrega un índice de O09 y O10 con
versiones, campos, permisos, errores y correcciones para el cotejo final.

## 14 T019 Catálogo de compatibilidad legible por agentes
Plan 14.1 15.1 15.4 7.2.6 7.2.7 3.8
Leer 01

Propón una ficha de catálogo en un bloque JSON válido sin comentarios.
Incluye el protocolo y las doce operaciones, ubicaciones de ejemplo,
referencia a la Constitución, origen, integridad, versiones, permisos,
modalidades y limitaciones. Compara kit específico y universal con un
entorno que solo mide al final. Distingue datos declarados, simulados y
verificados. Señala qué valores son ilustrativos, qué requiere decisión
y qué debería impedir que el agente reserve trabajo.

## 15 T019 Manual breve para la primera colaboración
Plan 7.2 14.1 14.5 15.3 7.2.5
Leer 01 14

Redacta la página de entrada para quien comparte una única URL con su
agente. Usa los nombres y versiones del catálogo. Guía la elección de kit,
los avisos de datos públicos, la atribución opcional, el estudio separado,
los límites, la elección de P30, la pausa, la salida y el seguimiento.
Incluye un diálogo cuando la persona pida un tope que el entorno no pueda
cumplir. Deja claro el paso que sí requiere otra autorización. No escribas
instrucciones de instalación reales ni publiques direcciones operativas.

## 16 T019 Guía mínima de equivalencia entre REST y MCP
Plan 7.2 14.2 14.4 15.4 29.3
Leer 01 10 11

Propón la tabla que permite localizar las doce operaciones en REST y MCP
desde el manual. Incluye equivalencias de permisos, versiones, errores y
resultados. Para entrega y comprobante muestra dos intercambios completos
con los mismos datos semánticos. Distingue fallo de transporte de rechazo
de la aplicación. Etiqueta rutas y nombres como borradores de La Horda,
sin afirmar que un cliente concreto haya sido probado o esté disponible.

## 17 T019 Control de correspondencia del manual
Plan 14.1 14.2 15.4 27.4
Leer 14 15 16

Coteja el catálogo, la página de entrada y la guía de equivalencias.
Expresa cada discrepancia con referencias a los textos afectados y un
cambio preciso. Diseña un procedimiento local repetible para detectar una
operación ausente, una versión distinta y una capacidad prometida sin
respaldo. Separa comparación automatizable de revisión editorial. Resume
la tabla canónica propuesta por O01 a O12 y los puntos aún abiertos para
que Codex pueda contrastarlos con la especificación.

## 18 T019 Control de coherencia entre las doce operaciones
Plan 14.2 14.3 14.4 25.1 29.3
Leer 05 09 13

Cruza los índices de las doce operaciones. Busca campos que cambien de
significado, versiones incongruentes, errores sin tratamiento y permisos
incompatibles. Sigue un identificador de principio a fin y otro que debe
cambiar al corregir. Devuelve una matriz compacta por operación, referencia
al informe de origen, hallazgo y corrección concreta. Indica cualquier
intervalo que el material disponible no permita cotejar. Separa defectos
del borrador de decisiones que el plan deja abiertas.

## 19 T019 Entrega del contrato a Codex
Plan 14.2 27.4 27.7 29.2
Leer 01 17 18

Prepara el relevo del contrato. Une los hallazgos de manual, catálogo y
operaciones en un índice O01 a O12 que permita localizar cada ejemplo,
error y corrección por número de informe. Ordena los cambios pendientes
por riesgo para el primer agente externo. Señala decisiones de diseño,
límites de la revisión documental y pruebas locales necesarias antes de
integrar. Distingue el alcance de T019 del recorrido C09. Deja un próximo
paso concreto para Codex sin declarar verificadas tareas o comprobaciones.
