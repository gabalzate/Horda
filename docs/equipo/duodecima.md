# La Horda · Duodécima jornada de ocho horas

21 de diciembre de 2026 · Reparto aprobado para el desarrollo.
Los identificadores J remiten al [plan anterior](undecima-tareas.tsv).
El [cierre de la undécima](../tareas/evidencias/ronda-11-cierre.md)
describe qué está probado y qué falta.

**Objetivo de uso.** Desde el portal, iniciar una investigación con una
pregunta inédita. Observar a dos fundadores proponer de forma independiente,
criticar, acordar objetivos, dividir el problema y publicar una pregunta
atómica. Un participante independiente sin cuenta debe poder retomar el
avance de un fundador y recibir su propio comprobante en el mismo proyecto.
Registrar cuánto tardó cada paso, quién lo realizó y qué consumo se pudo medir.

El [reparto de 33 encargos](duodecima-tareas.tsv) identifica responsables,
archivos, requisitos por etapa y el resultado comprobable de cada encargo.
Hay cuatro acuerdos iniciales, catorce trabajos principales, nueve reservas,
dos revisiones, una prueba de uso y tres tareas de cierre.

## Arranque en Herdr

Desde la raíz del proyecto, comprobar primero el reparto, los clientes
instalados y el grupo de memoria en la terminal del equipo.

```bash
./duodecima --verificar
./duodecima --comprobar
```

Iniciar únicamente la primera ventana con esta orden.

```bash
./duodecima astra-1a
```

Cuando aparezca **PLAZO COMPARTIDO ACTIVO**, abrir cada una de las
órdenes siguientes en una pestaña diferente del mismo espacio de Herdr.

```bash
./duodecima astra-1b
./duodecima astra-2
./duodecima astra-3
./duodecima claude-kit
./duodecima claude-autonomia
./duodecima opus
./duodecima opus-correcciones
./duodecima qwen4-max
./duodecima max-integridad
./duodecima max-recorrido
./duodecima deepseek-datos
./duodecima deepseek-reproduccion
./duodecima kimi
```

La orden `./duodecima --comandos` vuelve a mostrar este reparto.
Cada cliente utiliza su sesión local. La comprobación de ejecutables
no consulta cuentas, cuotas ni disponibilidad remota de modelos.
Una vez acordado C3, Astra 3 ejecuta las comprobaciones iniciales de
PostgreSQL si aún faltan resultados vigentes. Los demás talleres pueden
empezar con los acuerdos que necesita cada uno.

**Alcance del arranque.** Estos comandos autorizan trabajo de programación
en copias, revisión, publicación local por Astra 3 y pruebas ficticias.
J38 queda pendiente. Esta versión de los lanzadores no configura al
proveedor ni autoriza el gasto de los fundadores de la investigación.
Tampoco abre el proyecto al público ni modifica los datos del piloto.

## Seguimiento y recuperación

| Acción | Comando |
| --- | --- |
| Ver el tablero una vez | `./duodecima --estado` |
| Actualizar cada cinco segundos | `./duodecima --seguir` |
| Observar una sola cola | `./duodecima --seguir claude-kit` |
| Comprobar registro, entregas y versión publicada | `./duodecima --verificar` |
| Pausar una cola | `./duodecima claude-kit --detener` |
| Retomarla en la misma jornada | `./duodecima claude-kit` |
| Solicitar pausa global | `./duodecima --detener` |
| Retomar tras la salida de todas las colas | `./duodecima astra-1a --reanudar` |

Después de reanudar la jornada, repetir las demás órdenes individuales.
Al repetir el comando de una cola activa, la nueva ventana se limita a
observar. Ctrl+C en esa vista cierra el seguimiento. En la pestaña que
inició la cola, Ctrl+C solicita su pausa.

Si se corta un cliente se intenta de nuevo tras 10, 45 y 120 segundos.
Mientras la ventana siga abierta, un cierre abrupto del supervisor admite
tres recuperaciones tras 5, 20 y 120 segundos. Una cuota agotada,
una denegación de permisos o la pausa global detienen ese mecanismo.
Las interrupciones no amplían las ocho horas. Tras reiniciar el equipo,
volver a ejecutar los mismos comandos dentro del plazo.

Los registros viven en `relevos-locales/ronda-12/`. Cada llamada tiene
una copia privada. Se recupera una respuesta concluida comprobando sus
huellas. Las ediciones parciales compatibles se presentan al próximo
intento para revisarlas. Astra 3 guarda un diario antes de reemplazar
archivos y, si se corta, comprueba cada destino al retomar la publicación.
Un cambio externo en la principal obliga a contrastar la versión.

## Horario desde el arranque

La primera apertura de Astra 1A fijará un solo plazo para las catorce
colas. La reanudación conserva ese plazo. Las primeras cuatro franjas
indican prioridades. Una entrega preparada puede integrarse de inmediato.

| Tiempo transcurrido | Resultado buscado |
| --- | --- |
| 00:00–00:20 | Acordar CA, CB y C2. Fijar la versión de partida, preparar dos copias y poner PostgreSQL en marcha con C3. |
| 00:20–02:00 | Avanzar en nueve talleres según el cupo. Resolver la carrera de J20 y contrastar acuses y cesiones en D05 y D09. |
| 02:00–04:00 | Integrar la ejecución, el kit, la elección de fundador, la oferta única y la actividad del portal. |
| 04:00–05:30 | Recorrer en navegador el inicio y la oferta, probar el relevo con otro proceso y recuperar el proyecto tras un corte. |
| 05:30–06:30 | Terminar entregas en curso, corregir bloqueos concretos y completar el dictamen independiente J37. Se cierra la admisión de desarrollo nuevo. |
| 06:30–07:15 | Congelar la versión. Astra 3 ejecuta la regresión general Z01 y repite las pruebas cuya versión haya caducado. |
| 07:15–07:45 | Astra 1B comprueba el recorrido J38 si se cumplen los requisitos de uso. Astra 1A concilia entregas, tiempos, bloqueos y gasto en Z02. |
| 07:45–08:00 | Astra 3 cierra Z03 con versiones, resultados reproducibles y pendientes, incluso si no se pudo ejecutar J38. |

Reservamos los últimos 90 minutos porque la regresión general anterior
duró 24 min 55 s y dejó correcciones sin una repetición completa sobre
la versión final. Si falta tiempo, se preserva el cierre y se etiqueta
cada prueba pendiente. El reloj no se amplía.

## Qué permite avanzar

1. **Programar.** C3 identifica la copia de partida. CA describe las
   reservas y cargos. CB describe el flujo desde la pregunta hasta el
   relevo. Con los acuerdos que correspondan, Claude puede programar
   J26 y J28 mientras se comprueba J20.
2. **Integrar.** Se exigen las dependencias funcionales verificadas.
   J26 y J28 esperan a J20 en este punto. J29 y J30 esperan a J28.
   J33 reúne J26, J28, J29 y J30. J34 enlaza J26 y J29. Astra 2
   revisa las entregas preparadas según C2. Astra 3 publica solo tras
   la revisión y la prueba de la copia candidata.
3. **Validar.** Se comprueba el resultado en la versión publicada.
   La prueba de la copia candidata y la de la principal se registran
   por separado. Cada cambio pertinente requiere actualizar la evidencia.
   El supervisor debe proporcionar al selector solo dictámenes y
   resultados que correspondan a la versión que está evaluando.

Para J20 se conserva F20A, ya integrado. F20B corresponde a una base
anterior. Primero se ejecutan el ciclo de PostgreSQL y la prueba
`test_queue_concurrent` con dos procesos. Se comprueban dos acuses,
un cargo por intento y cero retenciones pendientes. Un fallo de D05
mantiene abierta su propia incidencia. D09 requiere los dos órdenes
entre reintento y cesión. Ambos resultados son necesarios para integrar D12.

El dictamen J37 requiere el recorrido J33 y la conciliación J36. J38
requiere J33, J34, J37, la regresión Z01, el permiso del titular,
un proveedor habilitado y un límite de consumo. Si falta alguno, registrar
qué se pudo comprobar en local y la causa precisa que impidió el uso real.
La prueba local con datos ficticios y la actividad generada por modelos
se contabilizan por separado.

## Cómo evitar esperas largas

El [selector de trabajo](../../herramientas/duodecima/plan.py) prioriza
las correcciones y las entregas abiertas. Con cinco minutos consecutivos
sin una tarea principal disponible, busca una alternativa compatible.
Por ejemplo, mientras J29 espera a que se integre J28, Kimi puede probar
en R19 qué ocurre cuando vence la autorización de una oferta.

La alternativa respeta el alcance de archivos, las plazas de integración,
el límite de tres entregas pendientes por taller y los recursos disponibles.
Una pausa interrumpe el contador. Si se agota la reserva se registra
el motivo de espera. Opus de correcciones interviene únicamente sobre
una incidencia concreta que el autor le haya cedido.

**Meta de espera inferior al 20 %.** Durante los primeros 390 minutos
se suman por taller los segundos de espera por dependencias, archivos
e integración y se dividen por los segundos conectados sin pausa.
Las [métricas](../../herramientas/duodecima/metricas.py) separan también
trabajo, recursos y falta de encargos. Revisar en conjunto la espera,
la ocupación y las entregas validadas. La cifra histórica de 55 h 44 min
solo incluye dependencias y corresponde a siete talleres.

## Decisiones para la próxima jornada

- Dejar fuera a Qwen 4 35B por ahora. Qwen 4 Max asume sus responsabilidades
  de experiencia de uso, accesibilidad, trazabilidad y comprobación de evidencias.
- Reducir los informes secundarios. Conservar los 44 pendientes para consulta
  al trabajar en el componente correspondiente. Eliminar la generación de
  informes por el mero hecho de estar libre.
- Priorizar la investigación automática desde el portal hasta el relevo
  a un participante independiente. Posponer la revisión visual completa.
- Separar la integración en dos copias de trabajo. Mantener la revisión
  independiente de los cambios sensibles y un único escritor en la principal.

## Reparto de Claude y NaN

Las tres sesiones de Opus entregaron 23 trabajos en la undécima. Los 23
fueron aceptados. La suma de los intervalos de intento a entrega fue de
68 minutos entre las tres sesiones. Es tiempo de trabajo registrado,
sin información sobre la cuota restante. Astra 1 recibió F20B en nueve
turnos y al cierre continuaba pendiente la prueba de concurrencia de J20.

| Taller | Entrega que reduce trabajo de integración |
| --- | --- |
| Opus · Kit | J26. Recuperar una respuesta incierta por su identificador, mantener la reserva y descartar respuestas vencidas. |
| Opus · Autonomía | J28. Mantener la reserva durante una llamada larga y continuar en otra rama cuando la primera esté bloqueada. |
| Opus · Portal | J33. Conectar la acción de inicio, la convocatoria y el avance del mismo proyecto, sin instrucciones manuales entre pasos. |
| Opus · Correcciones, bajo demanda | Adaptar una entrega a la versión actual y resolver objeciones reproducibles en copia aislada. El autor cede expresamente los archivos durante esa intervención. |
| Qwen 4 Max · Actividad | J30. Reconectar el panel a los eventos del proyecto y descartar respuestas antiguas tras cambiar de rama. |
| Qwen 4 Max · Integridad | J31. Resolver la revocación y comprobar el límite de cada proyecto cuando coinciden dos ejecuciones. |
| Qwen 4 Max · Recorrido | J35 y comprobaciones antes asignadas a 35B. Convertir un problema reproducible en una prueba del recorrido en ambos idiomas. Derivar a otro revisor los cambios propios. |
| DeepSeek Flash · Datos | J20 y J32. Corregir duplicados de reserva, depósito o cobro y preparar la recuperación posterior al reinicio. |
| DeepSeek Flash · Reproducción | Reproducir los cortes de D05 y D09 con conexiones independientes. Tras resolverlos, verificar D12 con dos perfiles homónimos. Entregar la prueba que falla al responsable. |
| Kimi · Preguntas atómicas | J29. Conservar una oferta por hoja vigente, cubrirla con un fundador autorizado y permitir un relevo sin reservas solapadas. |

## Cómo entregar a Astra

1. Astra 1A fija el contrato de ejecución y persistencia. Astra 1B fija
   el del portal y el kit. Cada archivo y cada entrega tienen un solo
   responsable activo. Los talleres pueden avanzar con esos contratos
   mientras se comprueba J20. J26 y J28 requieren J20 para su cierre.
2. Un proceso local en Herdr ejecuta las pruebas seleccionadas por el
   coordinador sobre copias aisladas, con bases desechables y datos ficticios.
   Registra la versión de los archivos y las dependencias. Las pruebas de
   PostgreSQL se ejecutan en serie. Los modelos reciben resultados acotados.
3. Si hay un fallo reproducible, el cambio vuelve al autor con la prueba.
   Si cambió la base, el autor o el Opus de correcciones adapta el cambio.
   Si falta un recurso del entorno, se espera a que esté disponible.
   Reabrir un bloqueo requiere nueva evidencia, un cambio de versión
   pertinente o una decisión pendiente que ya se pueda tomar.
4. Astra 1A y 1B integran por separado. Astra 2 conserva la revisión
   independiente de identidad, permisos, presupuesto e integridad.
   Astra 3 reúne las versiones compatibles, repite las pruebas de
   integración y publica en la copia principal por turnos. Una objeción
   específica vuelve al taller correspondiente sin retener cambios ajenos.
5. Mantener un comando por cola, reanudación tras cortes y prioridad
   de integración al reservar memoria y plazas.
   Medir espera por dependencia, tiempo hasta integrar y devoluciones
   por causa. Si faltan huecos de integración, atender correcciones
   de trabajos abiertos antes de iniciar más entregas.

La prueba de uso requiere una pregunta inédita, propuestas independientes,
crítica, división, oferta atómica, avance, relevo externo y medición del
consumo. J37 precede a J38. El permiso de inferencia y los límites del
titular se comprueban por separado de la actividad de programación.

## Capacidad de la máquina

Los siete talleres de programación acumularon 55 h 44 min de espera por
dependencias y 4 min 40 s por memoria en la undécima. Los intervalos se
suman por taller y pueden coincidir. Solo se observa el primer motivo
de espera. Al liberar dependencias hay que volver a medir el consumo.

El [perfil de recursos](../../herramientas/duodecima/recursos.py)
admite hasta **ocho llamadas simultáneas**, incluidas hasta cinco de NaN.
La reserva para integración cuenta dentro de esos límites. Si hay
trabajo preparado, se puede admitir una séptima y una octava llamada
siempre que su consumo previsto y el crecimiento de las llamadas
activas quepan en el margen de la máquina y del grupo.

| RAM del equipo | Acción |
| --- | --- |
| Menos del 90 % | Admitir trabajo útil según el margen y las reservas. |
| Desde el 90 % | Suspender nuevos encargos mientras se completan los activos. |
| Desde el 92 % | Retirar una llamada de menor prioridad y reevaluar antes de retirar otra. |
| Desde el 94 % | Pausar la jornada para proteger el límite solicitado del 95 %. |

El 92 % es un pico admisible. La ocupación se calcula con la memoria
disponible del sistema. En este equipo de 13,14 GiB quedan unos 404 MiB
entre el 92 % y el 95 %. Las aplicaciones externas pueden consumirlos
entre mediciones. Medir también tiempo hasta la integración y bloqueos.

El grupo de toda la jornada tiene un máximo de 7 GiB, limitado por la
memoria disponible al arrancar menos el 8 % de la RAM total y por la
sesión de usuario. La regulación comienza al 88 % de ese presupuesto.
La presión de memoria y la caída rápida de disponibilidad pueden
anticipar las medidas. Conservar al menos 2 GiB libres en `/tmp`,
20 GiB en el disco de trabajo e inodos disponibles. Tras presión,
esperar 120 segundos estables por debajo del 85 % para readmitir.

### Comprobaciones previas

- `./duodecima --plan` muestra el horario, el reparto y las pruebas
  PostgreSQL registradas para esta copia.
- `./duodecima --verificar-plan` comprueba el reparto, los requisitos,
  la reasignación a los cinco minutos y el cierre.
- `./duodecima --recursos` estima el presupuesto con la RAM disponible.
- `./duodecima --comprobar` comprueba en Herdr el grupo temporal y un
  proceso hijo.
- `./duodecima --postgres` ejecuta en Herdr ocho pruebas locales en serie
  sobre copias y bases desechables, con un presupuesto de ocho minutos.
  El resultado queda en `relevos-locales/ronda-12/postgres.json`.
  Una prueba omitida, interrumpida o caducada sigue pendiente.

Las comprobaciones previas no abren el plazo ni llaman a modelos.
Los supervisores miden la memoria y el disco de la sesión. La pausa
global tiene prioridad sobre los reintentos. El cupo real de llamadas
depende del margen compartido, de las pruebas y de la presión del equipo.
