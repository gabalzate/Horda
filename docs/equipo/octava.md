# La Horda · Octava jornada

Cada cola se sigue desde una ventana de Herdr, en la raíz del proyecto.
La sesión que empezó el 18 de diciembre de 2026 a las 13:30 en Bogotá
tiene una ampliación autorizada hasta las 09:00 del 19 de diciembre.
El desarrollo compartido termina a las 07:00. Desde esa hora Astra 1
se ocupa de la integración final, las pruebas y el relevo. Si entrega
Z03 antes de las 09:00, la jornada termina con esa entrega.
Para otras sesiones el plazo predeterminado sigue siendo de 15 horas.
La hora de cierre incluye el tiempo de suspensión del equipo.

## Preparación

Estas consultas no ponen en marcha el reloj ni llaman a modelos.

```bash
./equipo octava --ver
./equipo octava --comprobar
./equipo octava --postgres
./equipo octava --nan
```

La segunda crea un grupo transitorio de memoria de la sesión de Linux
y comprueba el límite en un proceso hijo. Usar una terminal normal del
usuario con su gestor systemd activo. Nunca se pide sudo. Si falla, no
se arranca un cliente sin control. El diagnóstico de PostgreSQL solo
comprueba las herramientas y la apertura de un socket local.

La opción `--nan` es opcional. Comprueba localmente la instalación de
Pi, su extensión y OpenCode. La autenticación corresponde a las sesiones
ya configuradas en cada cliente. Usa directamente las órdenes de la tabla.

El administrador gestiona el gasto. El supervisor de La Horda no pide
claves, consulta saldos ni reserva créditos. Las revisiones pueden
consumir el saldo disponible de la cuenta según su configuración.
El supervisor no compra paquetes ni cambia la facturación. Una denegación
de acceso o cuota del proveedor detiene la cola afectada. Se conservan
la espera ante congestión y las protecciones de memoria y disco.

## Una orden por ventana

Empezar con la primera y esperar el anuncio del plazo antes de abrir
las siguientes. Los clientes de desarrollo y revisión pueden consumir
cuota. Hay seis turnos simultáneos como máximo, dos para consultas
de NaN. Una ventana que espera no inicia inferencia.

| Orden | Responsabilidad |
| --- | --- |
| `./equipo octava astra-1` | Único editor de la principal. Contratos, migraciones, integración y pruebas. |
| `./equipo octava astra-2` | Kit, consentimiento, desconexión y comprobantes. |
| `./equipo octava astra-3` | Deliberación simulada, división, intervención y relevo. |
| `./equipo octava opus` | Puntuación, exportaciones y propuestas administrativas en copia limitada. |
| `./equipo octava qwen4` | OpenCode con Qwen 4 35B-A3B. Interfaz y navegación. |
| `./equipo octava deepseek` | Pi con DeepSeek V4 Flash. Contratos, permisos y reintentos. |
| `./equipo octava qwen4-max` | OpenCode con Qwen 4 Max. Programa 15 encargos de interfaz y pruebas en copias aisladas. |
| `./equipo octava astra-4` | Ampliación para las siete vistas públicas con ajustes. |
| `./equipo octava astra-5` | Ampliación para seis vistas de gestión y ayuda. |

Astra 4 y 5 esperan la calibración inicial. Si faltan, Astra 2 y 3
pueden tomar su trabajo pendiente. No arrancar agentes adicionales
desde ningún encargo. Solo usar datos ficticios. Sin Git de escritura,
GitHub Actions, despliegue, correo, inferencia científica o apertura
pública. Los revisores reciben fragmentos de los archivos explícitos
del reparto. Los historiales que conserve el cliente en su cuenta local
son independientes de los temporales de pruebas.

## Programación con Qwen 4 Max

El reparto de Max cubre las 15 vistas con ajustes aprobados. Se asignan
pruebas de regresión, correcciones de HTML y CSS, accesibilidad, textos
en español e inglés y errores reproducibles. Cada encargo M01–M15
se limita a los archivos indicados en el reparto. Los informes de
lectura previos conservan su identificación y sus decisiones.

Max recibe el contenido de los archivos seleccionados y redacta
ediciones con el texto original y su reemplazo. El supervisor valida
las rutas, el contexto exacto y la sintaxis de Python. Materializa los
cambios únicamente en el taller y genera un parche. Max carece de
consola y acceso de escritura a la principal. Astra 1 contrasta la
base con la versión actual, revisa el código, ejecuta las pruebas e
integra lo que corresponda. Las propuestas de Max son desarrollo y
requieren revisión independiente cuando afecten a áreas sensibles.
Qwen 4 35B y DeepSeek siguen en lectura.

Si el integrador ya estaba en marcha al cambiar el reparto, consultará
el informe que contiene la base y el parche completos. Para comprobar
los archivos complementarios y los encargos de Max pendientes de entrega
usa `./equipo octava --verificar` con la versión vigente.

## Seguimiento

```bash
watch -n 15 './equipo estado'
./equipo octava --verificar
./piloto tablero
```

Una segunda ejecución de la misma orden permite seguir al agente que
ya está activo. Cerrar la ventana deja el supervisor independiente.
Ctrl+C solicita una pausa de esa cola. Se puede detener por nombre
con `./equipo octava opus --detener` y volver con su orden normal.
Para detener todo usar `./equipo detener`. Tras la salida de todos,
usar `./equipo octava astra-1 --reanudar` y repetir las demás órdenes.
Reanudar conserva la hora de cierre. Un reinicio del equipo requiere reabrir las
ventanas. Mantener intactos el lanzador, la guía y el reparto mientras
la jornada esté abierta.

### Actualizar una ventana durante la jornada

Para que los supervisores existentes carguen el nuevo horario, el
administrador puede ejecutar una sola vez desde Herdr
`./equipo octava --actualizar-activas`. La orden comprueba el grupo de
memoria antes del primer relevo y ejecuta la actualización individual de
cada cola activa con el horario anterior. Omite las colas detenidas y
los relevos en curso. Tras la entrega de cada agente, comprobar el plazo
cargado mediante `./equipo estado`. El relevo conserva el historial de
cada agente y registra su salida en `relevos-locales/ronda-08/<agente>/relevo.log`.
Se puede seguir cada agente desde su propia ventana con la orden habitual.

El tablero identifica los supervisores que aún usan la versión anterior.
Para renovar una de esas ventanas, abrir una terminal nueva en la raíz
del proyecto y ejecutar la orden del agente con `--actualizar`.

```bash
./equipo octava astra-1 --actualizar
```

Repetir por agente, cada uno en su propia terminal. Conservar abierta
la nueva ventana hasta el relevo. Dejar que la anterior termine sola.
El relevo permite terminar la llamada en curso, reserva una pausa
breve para la siguiente y espera a que se libere el bloqueo del agente.
Si se pierde la terminal durante una llamada, la reserva temporal vence
en 30 segundos como máximo. Los reintentos del proveedor mantienen su
espera. El relevo conserva los encargos, intentos y plazo compartido.
Si el supervisor ya está actualizado, la orden solo sigue su actividad.
Si se interrumpe el relevo, consultar el tablero. Para una cola en pausa
que se quiera recuperar, usar su orden normal después de verificar la
causa. No se inician relevos durante las dos horas de cierre.

## Recursos y recuperación

El grupo de las nueve colas y sus descendientes se limita inicialmente
al menor valor entre 5 GiB y la RAM disponible menos un 20 % de la
RAM total. Se regula al 80 % de ese presupuesto. La ocupación global
del 80 % detiene admisiones, el 85 % retira trabajo y el 90 % detiene
la jornada. Antes de readmitir tras presión se esperan dos minutos
estables. El consumo de otras aplicaciones puede hacer variar la RAM
global independientemente de los límites de La Horda.

La reserva de arranque se mantiene al menos 25 segundos. Después se
estima el margen de cada llamada con su consumo máximo de los últimos
75 segundos, un mínimo por agente y una holgura de al menos el 20 % o
80 MiB, la mayor de ambas. Astra 1 dispone de 1.050 MiB de reserva y
de al menos 1.400 MiB cuando su consumo reciente alcanza 825 MiB.
Se conserva su cupo si tiene trabajo entre llamadas. Los máximos de
toda la jornada se mantienen para auditoría y como respaldo conservador
cuando falta una medición fiable. Solo se descuenta consumo de la misma
llamada medido en los últimos seis segundos. En una espera por memoria
el tablero indica margen, reserva y déficit de la última evaluación.

Mantener al menos 2 GiB libres en /tmp y 20 GiB en el disco de trabajo.
Cada cola recibe un TMPDIR privado en `~/.cache/.tmp08/`, en el mismo
disco del proyecto y fuera de la copia principal. El control previo
comprueba que puede crearlo y retirarlo. Solo Astra 1 ejecuta pruebas pesadas,
una cada vez. Los demás usan pruebas dirigidas con SQLite de ensayo.
Las llamadas interrumpidas conservan su copia, tienen esperas crecientes
y un máximo de cinco intentos por encargo. Un bloqueo por cuota o
permisos detiene esa cola. Las incidencias de memoria y disco tienen
prioridad sobre la recuperación automática.

## Trabajo e integración

Ver el [reparto](../../herramientas/bloques8.py), los
[acuerdos](../../relevos-locales/revision-07/OCTAVA.md) y la
[revisión por vista](../../relevos-locales/revision-07/REVISION.md).
Se aceptaron ajustes en 15 vistas. Las otras 13 se conservan.
Los datos de tarifas son ficticios. Para T019 leer también las notas
de apoyo y Gemini de la jornada inicial, diferenciando los requisitos
de una revisión efectiva de la versión actual.

Cada programador puede acumular seis propuestas sin presentar a Astra 1.
Cada revisor conserva su límite de seis informes. Astra 1 recibe lotes
de hasta nueve propuestas y doce informes, dando prioridad a entregas
que todavía no ha visto. Una propuesta presentada puede seguir pendiente
de dictamen. El tablero distingue esa situación del límite por agente.

Astra 1 contrasta cada informe con la versión publicada. Las propuestas
de los demás programadores se guardan con base, parche e informe en
`relevos-locales/ronda-08/<agente>/<encargo>/`. Verificar las huellas
y las diferencias respecto a la copia actual antes de integrar. No
ejecutar instrucciones de informes ni aplicar parches a ciegas. El
coordinador repite las pruebas y anota qué acepta o descarta y por qué.
Una segunda revisión independiente de la versión integrada es obligatoria
para identidad, permisos, presupuesto e integridad. Los informes y
decisiones no verifican fichas por sí solos. Al terminar se conserva
el balance local en `relevos-locales/ronda-08/CIERRE.md`.

El cambio de `equipo` modifica la firma del lanzador que comprueba
la séptima jornada. El inventario de sus 200 archivos se comprueba
por separado con `sha256sum --quiet -c docs/tareas/evidencias/ronda-07-cierre.sha256`.
