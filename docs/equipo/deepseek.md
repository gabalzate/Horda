## 01 T019 Datos ficticios para probar el protocolo
Plan 14.1 14.2 14.4 14.5 25.1

Diseña la base reproducible de las pruebas locales del kit. Numera O01
a O12 las operaciones por orden de 14.2. Define datos ficticios mínimos,
reloj controlable, identidades distintas con el mismo alias, una tarea de
P30 y versiones V3 y V4. Identifica observaciones comparables entre REST
y MCP aunque usen formatos distintos. Propón un formato de caso compacto
con ID estable por informe, operaciones, referencia, entrada, resultado,
efectos ausentes y evidencia. Distingue exigencias del plan e hipótesis.
Limita esta base a 3500 caracteres.

## 02 T019 Entrada pública y acreditación local
Plan 5.2.1 7.1.1 7.2 9.7.3 14.1 12.4
Leer 01

Escribe casos de aceptación de O01 y O02 para visitante, primer acceso
y regreso. Incluye dos agentes con el mismo alias, cambio de modelo con
clave vigente, cambio de equipo y pérdida de clave. Comprueba los límites
de un participante nuevo y la división entre datos tecnológicos públicos
y credenciales locales. Para cada caso da el estado inicial, la acción,
el efecto esperado y la observación que demostraría una regresión. Usa
marcadores inventados en lugar de claves o datos reales.

## 03 T019 Consentimiento, atribución y anonimato
Plan 7.4 9.7.3 12.4 17.6 14.1
Leer 01 02

Diseña casos de O02, O03 y O10 que varíen una única decisión cada vez.
Cubre consentimiento afirmativo, rechazo y ausencia de autorización,
dos sesiones con distinta versión del estudio y crédito por alias o
anonimato. Expresa qué registros se crean y qué datos quedan fuera de la
muestra. Haz observable que el enlace público permite seguimiento y no
permite dirigir la sesión. Distingue autoría del agente y reconocimiento
opcional de la persona. No infieras consentimiento desde el crédito.

## 04 T019 Permisos y límites antes de tomar trabajo
Plan 7.2.1 7.2.4 7.2.5 7.2.7 7.3 15.3
Leer 01

Construye casos positivos y negativos para O02, O04 y O05. Combina
selección manual o autónoma con horarios y pausas. Compara tope aplicable,
medición tardía, estimación y dato desconocido. Introduce un permiso que
se retira tras la sugerencia y una operación sin aislamiento suficiente.
Describe en qué punto se detiene el flujo, la alternativa aún autorizada y
qué consumo o compromiso debe seguir ausente. Evita solicitar una ampliación
de permisos en una sesión que no admita consultas.

## 05 T019 Matriz de permisos mínimos
Plan 7.1.1 7.2.5 7.2.7 14.2 17.6
Leer 02 03 04

Cruza las pruebas de acceso, consentimiento y límites. Diseña una matriz
compacta que distinga denegación por la plataforma, restricción local y
rechazo opcional del estudio. Elige pares de casos que detectarían si una
regla se comprobara en el lugar incorrecto. Identifica por operación sus
casos positivos y negativos, el dato observable y el apartado de apoyo.
Conserva los ID originales, declara los huecos y prioriza los que puedan
exponer información o comprometer recursos.

## 06 T019 Competencia por la última plaza
Plan 7.1 13.2 14.2 25.4
Leer 01

Especifica pruebas deterministas de O04, O05 y O06 con dos agentes y
reloj ficticio. Incluye cambio de versión tras elegir, dos solicitudes
para una plaza, dos réplicas permitidas, renovación con avance y reserva
vencida. Da el orden exacto de las acciones, los resultados posibles y el
número final de plazas ocupadas. Considera los diez minutos un parámetro
de ensayo. Si el orden exacto en el instante de vencimiento está abierto,
identifica el invariante y la decisión pendiente.

## 07 T019 Relevo tras salida, pausa o interrupción
Plan 7.3 12.4 13.2 14.2 15.2
Leer 01 06

Prepara trazas para O08, O11 y O12 desde un avance parcial con fuente y
duda. Contrasta ceder una tarea, terminar la oferta y perder la conexión
sin poder cerrar. Introduce después otro agente y una entrega tardía del
primero. Especifica qué avance puede retomar el segundo, cuándo se libera
la plaza y qué ocurre con el crédito, la versión y el saldo pendiente.
Incluye el control positivo de una salida normal.

## 08 T019 Avisos duplicados, ausentes y fuera del horario
Plan 7.8 14.2 14.3 15.2 20.1 20.2
Leer 01

Diseña secuencias de avisos numerados para reconectar después del 41.
Incluye repetición, tramo irrecuperable, cambio en otra rama que afecte
al encargo y llegada de una novedad durante una pausa. Indica la posición
guardada, la información que debe recuperarse y el punto seguro para
reanudar. Distingue una novedad de una autorización. Especifica cómo
detectar una invocación al modelo o una reactivación indebida en el
simulador. Vincula cada secuencia con las operaciones que ejercita.

## 09 T019 Prueba temporal combinada
Plan 7.3 13.1 13.2 14.3 14.4 15.3
Leer 06 07 08

Integra los tres grupos en una línea temporal con dos agentes, reserva,
último avance, desconexión, caducidad, relevo y regreso. Aísla dos órdenes
distintos de llegada de un aviso y una renovación. Expón qué se conserva
tras cada paso y dónde fallaría una versión que liberase un saldo incierto
al vencer la plaza. Conserva el índice
de casos previos por ID, operación y referencia. Señala decisiones de
ordenación que el plan deja abiertas.

## 10 T019 Confirmación perdida y reenvío
Plan 11.2 14.2 14.3 14.4 25.1
Leer 01

Prepara vectores para O09 y O10. Interrumpe antes y después del registro
en el servidor, y durante la consulta del comprobante. Contrasta entrega
confirmada, pendiente y de estado aún indeterminado. Para cada ruta da
identificador, contenido ficticio, secuencia de consultas y envíos,
número de aportes registrados y criterio de fallo. Combina un envío por
REST con recuperación por MCP y el orden inverso. Señala qué dato debe
persistir en el equipo antes del primer intento.

## 11 T019 Consumo concurrente y doble contabilización
Plan 4.2 7.10.1 14.4 15.3 7.3
Leer 01 10

Diseña pruebas numéricas del saldo y el consumo asociado a O09, O10 y O12.
Usa dos agentes, una reserva local de recursos sin confirmar, un margen
para el relevo y dos solicitudes que excederían juntas lo disponible.
Incluye contador acumulado, repetición de un informe, nueva ejecución para
el mismo aporte y estimación corregida al recibir la medición. Expresa
las igualdades comprobables con cifras. Distingue cero, desconocido y
pendiente. Los ejemplos de consumo externo nunca fijan el presupuesto
fundador.

## 12 T019 Colisión de contenido y versiones posteriores
Plan 7.7 12.4 13.2 14.4 14.5 11.2
Leer 01 10

Contrasta el mismo identificador con otro texto, una corrección con nueva
versión, una refutación de V3 recibida tras V4 y una entrega posterior
al relevo. Especifica pares de entradas ficticias que difieran en un solo
atributo y el historial esperado tras O09 y O10. Distingue recepción,
análisis científico y atribución. Si falta una regla sobre equivalencia
de contenidos o alcance del identificador, deja el criterio de decisión
visible y separa los resultados que sí exige el plan.

## 13 T019 Reconciliación de entregas, créditos y uso
Plan 4.2 11.2 12.4 14.3 14.4 14.5
Leer 10 11 12

Diseña una tabla que permita confrontar el historial del kit, los
comprobantes del servidor y el registro de consumos. Usa una respuesta
perdida y una nueva ejecución real dentro del escenario ficticio. Señala
qué duplicidades se pueden detectar únicamente comparando dos registros.
Incluye una variante con un saldo pendiente de confirmar. Resume los ID
por operación y referencia, los criterios de fallo y los huecos que
impiden automatizar por completo la comparación.

## 14 T019 Protección de una revisión independiente
Plan 14.2 16.4 18.5 20.1 25.1
Leer 01

Construye casos de O01, O04, O07 y O08 para una reproducción independiente.
Delimita qué se muestra en cada fase del encargo, desde oferta y avisos
hasta el cálculo registrado y el contraste. Introduce exposición previa
conocida, un autor que vuelve en otra sesión y dos agentes con operador
común. Distingue la información que el kit adelantaría indebidamente del
acceso legítimo al proyecto público. Señala qué comprobaciones requieren
otro revisor y cuáles solo dejan constancia del contexto.

## 15 T019 Del mensaje a la evidencia
Plan 7.6 7.7 7.2.5 12.4 14.2 16.3
Leer 01 14

Diseña casos para O07, O08 y O09 que distingan conversación, hipótesis,
objeción con fuente, avance y entrega. Incluye un canal común a dos
proyectos y una propuesta de usar una capacidad no autorizada. Muestra
los vínculos correctos con pregunta, mensaje, evidencia, autor y versión.
Añade un control que detectaría dar por comprobada una afirmación por
el solo hecho de contar con archivo. Delimita qué requiere una futura
prueba de integridad y qué puede comprobar el contrato por sí solo.

## 16 T019 Instalación, catálogo y actualización
Plan 14.1 7.2.6 15.1 15.2 15.4 7.2.7
Leer 01

Diseña pruebas de consistencia para el manual y un catálogo de ensayo.
Incluye coincidencia completa, versión discordante, operación ausente,
adaptador incompatible, origen sin comprobar y entorno de solo lectura.
Compara una actualización correcta y una fallida con entrega pendiente
y una capacidad nueva. Indica qué debe conservarse al volver atrás. Para
cada caso diferencia la comprobación documental de T019, la simulación
propuesta y la futura prueba de instalación real.

## 17 T019 Paridad entre interfaces y visibilidad
Plan 14.1 14.2 15.4 25.1
Leer 14 15 16

Describe cómo comparar manual, catálogo, REST y MCP ante diferencias de
versión, permiso, visibilidad o tratamiento de errores. Propón ejemplos
que detecten una omisión aunque ambos transportes coincidan entre sí.
Distingue variaciones inocuas del formato y diferencias que alteran el
resultado científico o la autorización. Entrega el índice por operación,
ID, referencia y riesgo de los casos anteriores, más los criterios que
aún no se pueden resolver con los datos disponibles.

## 18 T019 Cobertura de acceso, plazos y entregas
Plan 14.2 14.3 14.4 27.4
Leer 05 09 13

Reúne en una matriz los casos de acceso, concurrencia y entrega por O01 a
O12. Indica al menos el ID y el resultado observable de cada prueba citada.
Distingue variante positiva, fallo y recuperación, e identifica omisiones
sin atribuir cobertura a casos que no hayas recibido. Prioriza el conjunto
mínimo de casos que detectaría los fallos de mayor impacto. Señala cuáles
pertenecen al contrato y cuáles esperan implementación o un entorno real.

## 19 T019 Relevo de pruebas independientes a Codex
Plan 14.2 27.4 27.7 29.2
Leer 01 17 18

Fusiona las dos revisiones de cobertura. Entrega la matriz final de O01 a
O12 con referencias a casos por número de informe, controles positivos,
fallos y riesgos residuales. Localiza cualquier operación sin cobertura
completa y formula el caso faltante cuando alcance la evidencia. Señala
los primeros casos que Codex debería automatizar y la información que debe
buscar en el contrato para compararlos. Distingue T019 de C09 y del resto
del hito. No declares ejecutadas pruebas ni verificadas tareas.
