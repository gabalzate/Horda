# La Horda · Décima jornada

La meta es crear una investigación en el portal, conectar fundadores mediante el kit y
seguir la deliberación hasta la primera tarea atómica. El trabajo debe quedar en el
producto que inicia `./piloto`, con PostgreSQL y las vistas aprobadas. El panel del
equipo informa de los recorridos probados y de los bloqueos de la versión publicada.

## Antes de empezar

Desde la raíz del proyecto en Herdr, comprueba los clientes, las referencias y los recursos.
Estas consultas mantienen el reloj detenido y no solicitan inferencia.

```bash
./decima --ver
./decima --verificar
./decima --nan
./decima --postgres
./decima --comprobar
```

La última orden prueba el grupo y un proceso hijo. Si falla, el supervisor bloquea la
ejecución. PostgreSQL informa de los ejecutables y del socket. El ciclo del servidor y
la recuperación deben probarse por separado. El catálogo local de NaN incluye
`nan/kimi-k3.1-pro`. La primera llamada real permitirá confirmar la disponibilidad de
la cuenta. Los clientes utilizan sus instalaciones locales. No se consultan saldos.

## Una ventana por agente

Abre primero `./decima astra-1`. Cuando informe del plazo abre Astra 3, Astra 2 y las
demás ventanas. El plazo compartido es de 12 horas con las dos últimas reservadas para
integración, pruebas y cierre. Cada orden vuelve a mostrar su propia cola si sigue activa.

| Orden | Función |
| --- | --- |
| `./decima astra-1` | Programar el recorrido completo, decidir los asuntos sensibles o en disputa, publicar y repetir pruebas. |
| `./decima astra-3` | Consolidar en una copia aislada y publicar por turnos los lotes ordinarios con dictamen y pruebas favorables. |
| `./decima astra-2` | Revisar los originales y emitir otro dictamen sobre la versión exacta de los consolidados ordinarios. |
| `./decima claude-kit` | Conectar el cliente instalado, las ofertas de planificación, los acuses y la continuidad. |
| `./decima claude-autonomia` | Deliberación, decisión del árbol, convocatorias y proceso de tareas. |
| `./decima opus` | Contratos del servidor, perfiles, permisos y transporte. |
| `./decima max-integridad` | Identidad, autorización, presupuesto y consistencia de los turnos. |
| `./decima deepseek-datos` | PostgreSQL, concurrencia, reanudación y unicidad de las entregas. |
| `./decima qwen4-max` | Actividad, cobertura de tokens y seguimiento. |
| `./decima kimi` | Continuidad de la memoria, árbol, bloqueos y participación. |
| `./decima qwen4` | Revisar el recorrido, los estados y las evidencias por versión. |
| `./decima deepseek` | Revisar permisos, consumo, reintentos y contratos por versión. |

Los agentes de desarrollo son distintos de los fundadores de una investigación. Esta
jornada implementa la conexión con los fundadores. Se usarán datos locales ficticios y
respuestas variables de prueba para verificarla. Las propuestas de investigación se
reciben del kit. La configuración de un proveedor y del límite diario de los fundadores
queda para su conexión. Mantener la inferencia de investigación desactivada en las
pruebas. No desplegar, abrir el proyecto al público, enviar correos, consultar servicios
externos desde los encargos, escribir en Git ni usar GitHub Actions.

## Integración

El inicio comprueba las huellas del cierre de la novena y recupera las 41 entregas
pendientes cuando está presente su registro. Sus nombres comienzan por `N9-`. Se
preserva cada original. El consumo anterior queda en su jornada. Las revisiones se
contrastan de nuevo sobre las bases actuales. Las diferencias de archivos se revisan
antes de incorporar cambios. Si una entrega quedó superada, registrar la causa.

### Publicación por turnos

La reserva se concede a un solo escritor de la principal. Una llamada de Astra 1
incluye toda la edición y la captura de su versión. Astra 3 no puede publicar
hasta que quede libre la reserva, incluso si Astra 1 ha interrumpido su llamada.

```text
  Taller -> contraste de Astra 2 (V) -> consolidado de Astra 3 (U)
                                               |
                     +-------------------------+-------------------+
                     |                                             |
          Parcial, sensible o dudoso                     Ordinario completo
                     |                                             |
                     |                                   Astra 2 revisa U (C)
                     |                                             |
                  Astra 1 <--- objeción, omisión o prueba fallida  |
                     |                                             |
                     |                                 Astra 3 prueba y publica (P)
                     |                                             |
                     +------------ Principal por turnos ------------+
```

- Un taller puede adelantar una sola continuación sobre cambios propios ya
  revisados y consolidados. Se guardan las huellas, la lectura y la dependencia
  en la entrega. Se bloquean los archivos compartidos. Astra 1 solo recibe la
  continuación cuando existe una decisión sobre el original. Si lo descartó,
  debe contrastar el incremento con la base publicada y excluir lo descartado.
- Durante el desarrollo Astra 1 recibe hasta tres originales de programación y
  dos informes de lectura. Se prioriza desbloquear distintos talleres y cada
  cuarto lote empieza por la propuesta que más lleva esperando. Los reintentos
  conservan el lote inicial. Al cierre vuelven los topes de nueve y seis.
- El contraste inicial V se limita a fragmentos. C identifica las versiones
  y lee el parche completo. Cada original requiere un dictamen explícito.
  Un conflicto, una omisión o un cambio de identidad, permisos, presupuesto
  o integridad se deriva a Astra 1. Se mantienen las decisiones por original
  `ACEPTO ID motivo`, `DESCARTO ID motivo` o `PENDIENTE ID motivo`.
- Solo se delegan archivos permitidos del kit, árbol, observación y pruebas.
  Astra 3 tiene hasta ocho minutos por intento para comprobarlos en otra
  copia del producto. Se ejecuta el comprobador fijo sobre pruebas locales
  de los archivos cambiados. Una omisión, una prueba vacía o fallida o la
  ausencia de confirmación devuelve el lote a Astra 1. El informe lo genera
  el entorno aislado de Astra 3. Astra 1 repite las pruebas en la principal.
- El supervisor coteja la copia, el resultado, los originales y la versión
  física bajo el bloqueo común. Solo copia los cambios aprobados. Si una
  escritura se interrumpe, el siguiente turno recupera la versión anterior
  o conserva el lote ya confirmado en el registro. Un cambio ajeno detiene la
  recuperación. El tablero separa dictámenes, publicaciones y continuaciones.
  Ninguna de estas cifras confirma un recorrido del producto por sí sola.

Ejecutar pruebas pesadas de una en una. Las revisiones parciales sirven para localizar
problemas. Para dar por verificados los cambios de identidad, permisos, presupuesto e
integridad se necesita una segunda lectura de la versión integrada. Conservar las
28 vistas aprobadas. El punto de entrada es la activación de una pregunta arbitraria
en el portal. Evitar rutas, páginas e identificadores ligados a los casos ficticios.

## Seguimiento

```bash
watch -n 15 './decima --estado'
./decima --verificar
./piloto tablero
```

El primer indicador muestra cuántos de seis recorridos locales cuentan con evidencia
de Astra 1. El estado inicial es pendiente. El supervisor coteja la referencia a la prueba
y la huella de los archivos citados. Un cambio posterior obliga a revisar la evidencia.
Se distingue entre recorrido probado en local, bloqueado y pendiente. El indicador no
certifica inferencia real, disponibilidad pública ni resultados científicos.

| Clave | Recorrido que debe quedar documentado |
| --- | --- |
| activar | El administrador crea una investigación y puede consultar su primer encargo. |
| proponer | Dos perfiles aportan propuestas propias sin consultar el original ajeno antes de la revelación. |
| deliberar | El lector consulta alternativas, debate y motivo de la decisión. |
| arbol | La decisión crea ramas y se puede elegir una tarea atómica disponible. |
| reanudar | Se interrumpe y recupera el trabajo sin duplicar avances, entregas ni consumo. |
| observar | Se consulta quién trabaja, qué falta y qué parte del consumo está medida. |

El informe de Astra 1 enlaza cada recorrido con su nota, archivos de producto y pruebas
según las instrucciones del supervisor. Si las comprobaciones quedan bloqueadas, anotar
el motivo. Durante una edición de la principal puede haber diferencias en la verificación.
Repetirla al finalizar la entrega. Los talleres y su estado viven en
`relevos-locales/ronda-10/`. El cierre se documenta en
`docs/tareas/evidencias/ronda-10-cierre.md`.

## Ampliación de los talleres de datos y seguimiento

Con la ampliación activa, `./decima --estado` muestra el inicio efectivo y los
límites de cada tramo. Solo DeepSeek Datos y Qwen 4 Max reciben nueve horas
a partir de la instalación. Repetir la orden conserva todos los plazos.
Los demás mantienen su horario, incluidas las dos horas de cierre de Astra 1.

Desde el comienzo del cierre se guardan las entregas de los dos talleres
en `diferidas` del registro y se mantiene un índice `SIGUIENTE.md` en la
carpeta de la jornada. Estas entregas quedan fuera de los lotes de Astra.
Al terminar Astra, las dos colas pueden reanudarse de forma independiente
hasta su límite. Al preparar la siguiente jornada, verifica el registro
con `./decima --verificar` y contrasta cada propuesta con la base vigente
antes de decidir si se incorpora.

Los nuevos encargos reúnen varios objetivos sobre el mismo conjunto de
archivos. Cada etapa pasa por el control de recursos y respeta el intervalo
del proveedor. Se valida la respuesta y se guarda antes de continuar.
Tras una interrupción se reconstruye la propuesta desde su base y los
avances guardados. Cada conjunto entrega un parche a revisión. Cuando
falta tiempo, se agotan los reintentos o los archivos crecen demasiado,
el informe distingue el avance parcial de los objetivos pendientes.

Las entregas originales siguen en revisión con sus reservas de archivos.
Cada taller ampliado puede acumular hasta doce propuestas nuevas pendientes
de decisión, de ellas hasta seis sin revisar. M10 vuelve a quedar disponible
si se omitió por el tamaño de entrada. Se conserva su intento inicial.

## Recursos y recuperación

- Se mantienen seis llamadas totales y hasta cinco de NaN, con arranque gradual.
  Tienen preferencia Astra 1 y, cuando hay parches preparados para combinar, Astra 3.
  La RAM global al 80 % suspende admisiones, al 85 % reduce carga y al 90 % detiene la
  jornada. El control conserva el margen adicional de memoria del grupo.
- Se requieren al menos 2 GiB libres en `/tmp` y 20 GiB en disco, además de inodos
  disponibles. Los temporales propios se crean en disco con prefijo `10-` dentro de
  `~/.cache/.tmp08/`. Una caída rápida del espacio libre también puede detener el grupo.
- DeepSeek Datos, Qwen 4 Max y Kimi admiten 150.000 bytes de archivos por turno.
  Max Integridad conserva 115.000. Un exceso se registra para repartirlo. La cola
  continúa sin truncar los archivos ni enviar esa petición al proveedor.
- Los fallos transitorios se reintentan hasta cinco veces por encargo o etapa. Si se pierde
  el supervisor con la terminal abierta, se intenta recuperar hasta tres veces.
  Ante cuota agotada o permisos denegados se detiene la cola afectada. Si se interrumpe
  Astra 1, las otras colas esperan para empezar nuevos turnos.
- Para pausar una cola usa Ctrl+C o, por ejemplo, `./decima kimi --detener`. Repite su
  comando para recuperarla. Para detener el conjunto usa `./decima --detener` y espera la
  salida. Reanuda con `./decima astra-1 --reanudar` y vuelve a abrir las órdenes restantes.
  Se conserva el plazo original. Tras reiniciar el equipo hay que abrir las terminales.
- Durante la jornada conserva sin cambios el lanzador, su reparto, esta guía,
  `PLAN.txt`, `AGENTS.md` y los registros gestionados por los supervisores.

Las pruebas del lanzador se ejecutan sin modelos en directorios temporales.

```bash
.venv/bin/python -B -W error -m unittest discover -s herramientas/decima
.venv/bin/python -B -W error -m unittest discover -s herramientas/publicacion10
```
