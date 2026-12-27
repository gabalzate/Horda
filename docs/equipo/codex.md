## 01 T006 Base reproducible y reparto
Plan 11.1 11.2 26.1 27.2 29.4

Lee las fichas de T006 y T019. Revisa los cambios existentes. Ejecuta
./piloto preparar, ./piloto tablero y ./piloto probar. Prepara la base de
módulos acordada y el entorno aislado del servidor con versiones fijas.
Usa primero la instalación local preparada, luego la caché local. Si
faltan paquetes, documenta el comando reproducible sin solicitar acceso
externo. Continúa con las piezas que puedas implementar y verificar.
Anota en la ficha T019 el encargo de Claude y la revisión de DeepSeek
si sus sesiones han arrancado. Asume la integración como coordinador.

## 02 T006 Base PostgreSQL aislada
Plan 10.1 11.2 25.3 27.2 29.4
Leer 01

Implementa y prueba el ciclo de vida de un clúster de ensayo privado
de esta copia con herramientas locales, socket local y datos ficticios.
No reutilices servicios, puertos, credenciales ni datos de otras bases.
Evita arranques duplicados, conserva los datos al detener y distingue
fallos reales de carencias del entorno. No alteres servicios del sistema.
Deja detenidos los procesos de ensayo al finalizar cada comprobación.

## 03 T006 Web y proceso de tareas
Plan 10.1 11.1 11.2 26.1 27.2
Leer 01 02

Crea la configuración de ensayo de Django, una vista de comprobación
local y un proceso de tareas del mismo proyecto que demuestre acceso
a la misma base. Delimita T006 frente a la cola persistente de T003.
Mantén el diagnóstico y las pruebas del tablero utilizables incluso
sin Django. Añade pruebas repetibles y comandos de verificación.

## 04 T006 Integrar los comandos locales
Plan 26.1 27.2 29.4
Leer 02 03

Completa ./piloto preparar, iniciar, probar y detener para el entorno de
ensayo sin romper tablero. Prueba arranques repetidos, fallo parcial,
parada, conservación de datos y ausencia de una dependencia. Distingue
pruebas omitidas y fallidas. Actualiza la guía con los comandos reales.
Evita procesos huérfanos y accesos a proveedores.

## 05 T006 Arranque limpio y evidencia
Plan 25.3 26.5 27.2 28.3 29.4
Leer 03 04

En una copia temporal limpia de los archivos de desarrollo, sin
credenciales, informes ni base anterior, verifica el arranque completo.
Incluye el tablero, el acceso web y del trabajador a la base de ensayo,
la parada y una prueba local repetible. Corrige defectos concretos. Solo
verifica T006 si han pasado todos sus requisitos y guardas evidencia
reproducible. Ante un bloqueo detalla lo pendiente y pasa a T019.

## 06 T019 Diccionario y acceso
Plan 7.1.1 7.2 14.1 14.2 27.4
Cruzar 05

Coteja 01 a 05 de claude/ y deepseek/ en relevos-locales/jornada/.
Contrasta cada versión, permiso y resultado con el plan. Convierte las
conclusiones comprobables en un glosario y ejemplos de acceso bilingües
para los identificadores del contrato en docs/protocolo/. Guarda las
decisiones pendientes por separado. No copies texto sin validarlo.

## 07 T019 Reservas, presencia y recuperación
Plan 7.3 13.2 14.2 14.3 25.4
Cruzar 09

Contrasta las entregas 06 a 09 de ambos especialistas con el glosario.
Documenta las transiciones observables y construye ejemplos ficticios
de concurrencia, vencimiento y relevo con pruebas locales que comprueben
sus invariantes. Mantén separados los ejemplos de la implementación
real de las operaciones de servidor.

## 08 T019 Entregas y comprobantes
Plan 7.10.1 14.2 14.3 14.4 15.3
Cruzar 13

Revisa los informes 10 a 13 de ambos agentes. Verifica qué identidad,
versión, clave de idempotencia y consumo sobreviven al reintento.
Incorpora ejemplos ficticios y pruebas locales de contrato, incluidos
los errores esperados al variar el contenido. Distingue las opciones de
diseño de las reglas aprobadas. No fijes el tope diario de fundadores.

## 09 T019 Manual y catálogo
Plan 7.2 14.1 14.2 15.4 27.4
Cruzar 17

Contrasta 14 a 17 de ambos especialistas con la documentación existente.
Prepara en docs/protocolo/ el manual y catálogo de ejemplo, comprueba
que describan las mismas capacidades y versiones. Implementa una prueba
local de paridad y casos negativos. Deja claro qué requiere aún un kit
instalable, un servicio real o un ensayo posterior.

## 10 T019 Auditoría de las doce operaciones
Plan 14.2 25.3 27.4 27.7 28.4
Cruzar 19

Lee los informes 18 y 19 de ambos especialistas. Coteja los doce casos de
14.2 con el manual, catálogo, ejemplos, respuestas y errores. Ejecuta y
mejora las pruebas locales. Registra discrepancias y referencias concretas
en T019. La revisión inicial de DeepSeek no certifica cambios posteriores
de permisos ni de identidad. Deja pendientes las segundas revisiones
necesarias. No declares C09 por la sola conclusión de T019.

## 11 T007 Historial y eventos
Plan 10.2 12.1 12.2 12.5 27.2
Requiere T006

Avanza en T007 según su ficha. Diseña y aplica el esquema a una base de
ensayo vacía y demuestra que se reconstruyen ambas versiones y su origen.
Añade pruebas de migraciones e historial y registra evidencia. Respeta
los límites de revisión y no implementes aún tareas dependientes.

## 12 T002 Evidencia compartida y versionada
Plan 11.2 12.1 27.2
Requiere T007

Implementa T002 según la ficha con almacenamiento aislado, huella y
versiones. Prueba que ambos procesos recuperen los mismos bytes y que
se detecten fallos. Identifica cualquier segunda revisión necesaria.

## 13 T003 Cola y comprobantes
Plan 11.2 14.4 27.2
Requiere T007

Implementa T003 y prueba la interrupción después de aceptar una
entrega. Demuestra el reintento sin duplicados al vencer la reserva.
Guarda las evidencias y los límites de lo probado en la ficha.

## 14 T001 Relevo de arranque
Plan 26.3 26.5 27.2 28.6
Requiere T002 T003

Prepara la demostración T001 con un procedimiento reproducible y
una prueba de reinicio de ambos procesos. Otra persona o agente debe
repetirla posteriormente. Deja esa comprobación como pendiente.

## 15 T006 Integración final y relevo de la jornada
Plan 26.5 27.7 28.4 28.5

Revisa las fichas afectadas y las entregas disponibles de ambos agentes.
Si faltó un especialista, documenta qué aportes quedan sin contrastar.
Repite ./piloto probar y ./piloto tablero, corrige regresiones acotadas y
deja los procesos de ensayo detenidos. Devuelve el resumen en español
con evidencias, tareas abiertas, segunda revisión, riesgos y el próximo
paso. Distingue los resultados del piloto de las pruebas del lanzador.
