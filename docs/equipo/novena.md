# La Horda · Novena jornada

El objetivo es demostrar la participación desde el manual hasta una
edición propia de la investigación ficticia P1. Las
[28 vistas](../../relevos-locales/revision-08/REVISION.md) conservan su
aprobación. Repetir las comprobaciones funcionales sobre ellas sin
rediseñarlas. La [base de partida](../tareas/evidencias/ronda-08-cierre.md)
y el lanzador de la octava se mantienen separados.

## Preparación en Herdr

En la raíz del proyecto, comprobar el reparto y los recursos antes de
iniciar el reloj. Estas órdenes solo hacen comprobaciones locales.

```bash
./novena --ver
./novena --verificar
./novena --nan
./novena --postgres
./novena --comprobar
```

La comprobación de memoria requiere la sesión de usuario de Linux con
systemd. Verifica el límite también en un proceso hijo. Si falla, el
supervisor impide ejecutar modelos sin el grupo de memoria. El
diagnóstico de PostgreSQL comprueba herramientas y socket Unix, no
el arranque real del servidor. Si falta acceso, separar las pruebas
bloqueadas y seguir con los ensayos independientes.

Pi y OpenCode usan las sesiones ya configuradas. La comprobación de
NaN informa de los programas locales. El proveedor confirma el acceso
al modelo durante la primera llamada. El lanzador no pide claves, ni
consulta saldos ni compra paquetes. Los clientes pueden consumir cuota.

## Una orden en cada ventana

Abrir primero `./novena astra-1`. Cuando indique el plazo compartido,
abrir las otras nueve ventanas. Cada comando permite tanto iniciar una
cola como volver a seguirla. Para esta jornada usar `./novena`. La orden
`./equipo estado` se conserva para consultar la octava.

| Orden | Modelo | Encargo |
| --- | --- | --- |
| `./novena astra-1` | Astra | Coordinar, programar los contratos, integrar y validar la copia principal. |
| `./novena claude-kit` | Claude Opus | Conectar las aclaraciones al kit, REST y MCP. |
| `./novena claude-autonomia` | Claude Opus | Continuidad, relevos, reservas e intervención humana. |
| `./novena opus` | Claude Opus | Edición de P1, refutación, evidencias y créditos. |
| `./novena max-integridad` | Qwen 4 Max | Adaptador de OpenResearch, archivos e integridad. |
| `./novena deepseek-datos` | DeepSeek V4 Flash | PostgreSQL, concurrencia y recuperación. |
| `./novena qwen4-max` | Qwen 4 Max | Integración y pruebas de regresión. |
| `./novena glm54` | GLM 5.4 | Ampliación de pruebas de clientes, continuidad y telemetría. |
| `./novena qwen4` | Qwen 4 35B-A3B | Lectura por versión del recorrido y sus evidencias. |
| `./novena deepseek` | DeepSeek V4 Flash | Lectura por versión de contratos, permisos y consumo. |

El [reparto](../../herramientas/novena/bloques.py) contiene 201 encargos
iniciales y 67 de reserva. GLM cuenta con 40 de esos 268 encargos.
Las dos colas de lectura revisan las versiones que se van integrando. Se
trabaja hasta el cierre, hasta agotar los encargos útiles o hasta que
falte cuota o autorización. Las colas que esperan no llaman a modelos.
Las últimas dos horas de las quince se reservan para la integración,
las pruebas y el informe de Astra. La suspensión del equipo consume
tiempo del plazo. Cada agente se lanza desde su propia ventana y ningún
encargo puede iniciar otros agentes.

## Seguimiento, pausa y recuperación

```bash
watch -n 15 './novena --estado'
./novena --verificar
./piloto tablero
```

El estado muestra llamadas activas, plazas de NaN, memoria, entregas,
pendientes y tokens solo cuando el cliente los comunica. Durante la
integración puede haber diferencias entre la copia principal y el
último inventario. Volver a comprobar al terminar la entrega.

- Ctrl+C pausa la cola de esa ventana. También sirve, por ejemplo,
  `./novena glm54 --detener`. Para volver a ella usar `./novena glm54`.
- Cerrar la terminal deja el supervisor activo. Repetir el comando
  permite volver a ver el avance. Con la ventana abierta se reintenta
  hasta tres veces la pérdida del supervisor por señal.
- `./novena --detener` solicita la pausa general. Tras la salida de
  las colas, usar `./novena astra-1 --reanudar` y repetir las órdenes
  individuales. Tras reiniciar el equipo se deben reabrir las ventanas.
  El plazo y los identificadores se conservan.
- Los errores transitorios tienen espera creciente y hasta cinco
  intentos por encargo. Cuota agotada o permisos insuficientes detienen
  la cola afectada. Si Astra se detiene, las otras colas esperan a que
  vuelva para iniciar trabajos nuevos.

## Memoria y almacenamiento

El grupo compartido admite hasta seis llamadas, con un máximo de cinco
de NaN. Si Astra tiene trabajo se reserva su plaza. Las sesiones de un
mismo modelo se contabilizan por separado y los arranques se escalonan.
Cada supervisor mide la RAM global y el consumo del grupo y de sus hijos.
Se utiliza el control de recursos ya probado de la octava jornada.

| RAM global | Medida |
| --- | --- |
| 80 % | Esperar antes de admitir más trabajo. |
| 85 % | Retirar trabajo y conservar los avances recuperables. |
| 90 % | Detener la jornada. |

El límite inicial del grupo es el menor entre 5 GiB y la memoria
disponible menos el 20 % de la RAM total. El control comienza a regular
al 80 % de ese presupuesto. El consumo de otras aplicaciones puede
cambiar entre mediciones. La memoria tiene prioridad sobre la concurrencia.

Los temporales usan un nombre exclusivo con prefijo `9-` dentro de
`~/.cache/.tmp08/`, en disco, compatible con las protecciones de las
pruebas de SQLite. Solo se eliminan temporales propios identificados
sin procesos activos. Se mantienen al menos 2 GiB libres en `/tmp` y
20 GiB en el disco de trabajo. La caída rápida del espacio también
interrumpe la jornada. Reanudar tras revisar la causa.

## Prueba de funcionamiento de La Horda

1. Activar una investigación ficticia y mostrar su árbol. Probar un
   reenvío simultáneo de la misma activación cuando PostgreSQL lo permita.
2. Conectar desde el manual dos clientes independientes, sin cuenta y
   con directorios privados diferentes. Identificar qué se probó con
   procesos independientes, HTTP local, REST interno o MCP por tuberías.
   Guardar instrucciones para la validación posterior con Claude Code
   y Pi, incluidos el manual y las acciones que podrá observar el usuario.
3. Reservar una pregunta, dejar un avance, desconectar al primer
   participante y retomar desde el segundo. Comprobar la pausa y la
   petición de intervención humana.
4. Proponer una aclaración con autor y evidencia mediante el kit. Un
   reintento por el otro transporte ha de conservar un único crédito,
   el comprobante, el consumo y el texto y dictamen originales.
5. Reproducir el cálculo, registrar la refutación y el dictamen de
   ensayo. Publicar una edición propia de P1 que enlace evidencias y
   créditos. Mantener abierta la tarifa actual. Los 6 EUR/h del ejemplo
   corresponden a 2029. Conservar aparte el proyecto de tarifas.
6. Comprobar el enlace de seguimiento tras un reinicio, la separación
   entre proyectos, la trazabilidad de la edición y la ausencia de
   dobles cargos. Dejar instrucciones para repetirlo desde Herdr.

## Integración y límites de la jornada

Astra es el único editor de la copia principal. Claude trabaja en
copias de archivos asignados. Los cuatro programadores de NaN proponen
ediciones de texto que el supervisor comprueba y aplica en sus copias.
Los otros dos revisores de NaN reciben textos por versión. Un informe
sobre un fragmento cubre solo ese fragmento. Exigir una segunda revisión
independiente de los cambios sensibles integrados y repetir las pruebas.
No aprobar automáticamente propuestas ni actualizar fichas por recuentos.

Solo Astra realiza pruebas pesadas, de una en una. Usar datos ficticios
y pruebas locales. Mantener separadas las comprobaciones que requieran
la transcripción documental de T009, una ejecución terminada y autorizada
de OpenResearch o acceso al alojamiento. No iniciar cómputo científico
externo, enviar correos, desplegar, abrir la investigación ni usar
GitHub Actions. No modificar el lanzador, esta guía, el reparto, el
acta ni los controles de memoria durante la jornada.

Los informes locales quedan en `relevos-locales/ronda-09/`. Al cierre
comprobar las decisiones, las omisiones y el ensayo completo. No
confundir una simulación local con la validación de un proveedor externo.
