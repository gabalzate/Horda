# La Horda · Corrección de la versión 27 y recorridos J33 y J34

El 21 de diciembre de 2026 se reprodujeron los 13 casos de Z01
que fallaban sobre la versión 27 de la jornada 12 (`f4a515bb8317`).
Se conservó el registro de esa jornada. El trabajo se repartió en
cuatro copias privadas para el portal, el kit y su inventario, J33 y
J34. Astra verificó las propuestas recuperadas, integró los archivos
y repitió los recorridos. Una revisión independiente contrastó la
privacidad del panel, los permisos, los titulares y la atribución.

**Pasaron 109 pruebas distintas.** Hubo 112 ejecuciones sin errores,
fallos ni omisiones. Tres casos de la selección inicial también
forman parte de los controles del kit y el inventario. Las series
se ejecutaron en paralelo y sus duraciones se solapan.

| Serie | Ejecuciones | Duración |
| --- | ---: | ---: |
| Casos que fallaban en la versión 27 | 13 | 4 min 7 s |
| Kit, inventario, motor, ejecución y controles de integridad | 91 | 2 min 15 s |
| Portal, panel, entrega y relevo | 7 | 2 min 7 s |
| Piloto con reinicios | 1 | 3 min 24 s |

Los 697 archivos de entrada de la copia aislada coincidieron con
la integración. Las huellas de validación de las tareas empiezan por
`63f0046076bd` en J33 y `0d2883b3c31d` en J34. El tablero conservó
52 fichas válidas. El piloto superó dos veces su límite anterior de
180 segundos. Con 270 segundos disponibles completó la prueba aislada
en 180,75 segundos y la ejecución final en 203,96 segundos.

## Diagnóstico

| Casos | Qué ocurría | Qué se comprobó después |
| --- | --- | --- |
| 6 | Las muestras de árbol y red rechazaban la base temporal en disco. | El portal crea su propio directorio privado con marca de propiedad. Se mantienen los rechazos a una base ajena. |
| 3 | La actividad del panel incluía el identificador privado de la reserva. | Una referencia al evento permite retirar la plaza. Se comprobaron liberación, pausa y reasignación tras vencer, incluso al cambiar la estimación de t1 a t2. |
| 2 | Un archivo excedía el límite de revisión y el par superaba el tamaño del mensaje. | Se trasladaron dos comprobaciones de navegación bilingüe al módulo de paginación. Se conservaron sus cuerpos, el inventario y los límites. |
| 1 | Nueve variantes de respuesta incierta reutilizaban una solicitud que ya estaba pendiente. | Cada variante usa un adaptador independiente. Repetir la solicitud conserva la reserva y evita un segundo intento. |
| 1 | El ejemplo citable usaba la versión del resultado para reservar una tarea sobre la pregunta. | La prueba contrasta el evento de P30 y toma la versión de la pregunta. |

## Resultado observado en una misma investigación

El ensayo local utiliza dos instalaciones de fundadores y una tercera
para el participante. El motor y el kit escriben en la misma base
SQLite desechable. La persona administradora inicia P1 desde el
formulario del proyecto. La prueba verifica el destino, el permiso
persistido y los acuses de dos autores distintos, Atlas y Nara.

```text
P1  Inicio #4  ->  Actividad #9  ->  Crítica #24
                                         |
                                   División de P1
                                         |
                                     P2 -> P4
                                            |
                         Primera oferta visible #84
                                            |
                       Atlas guarda y cede por REST
                                            |
                     Luz continúa por MCP sin cuenta
                                            |
             Una entrega, un enlace y un comprobante
```

Firefox 157.0 mostró las cuatro etapas con tres sondeos sobre el
mismo elemento de la ficha. Cuando la raíz ya es atómica, la ficha
explica el desenlace y deja de esperar una oferta de subpregunta.
El historial y la vista pública no exponen el sondeo administrativo.

Luz recibió el siguiente paso del fundador en otro proceso. La
reserva anterior ya se había liberado. El kit recuperó el comprobante
tras el corte por MCP y REST. El registro conservó una entrega y un
único informe externo de 73 tokens ficticios imputado a Luz. El
control independiente de J34 también comprobó 60 tokens ficticios del
fundador, sin reservas ni intentos pendientes al terminar.

## Reproducción local

Desde la raíz, con el entorno del proyecto y la caché local de
Firefox compatible con el adaptador de Playwright de J30, ejecutar

```sh
.venv/bin/python -I -B docs/tareas/evidencias/fase-13a-firefox.py
```

El guion abre Firefox sin ventana, valida los campos del formulario
y entrega el envío a Django Client con la sesión de prueba y la
protección CSRF. Cada actualización consulta de nuevo la base.
La consola muestra los números de evento. Los perfiles y la base
desaparecen al terminar. También se puede verificar la integración
sin navegador con el siguiente comando.

```sh
.venv/bin/python -B -m unittest -v pruebas.test_motor.MotorTests.test_portal_and_kit
```

Se pueden consultar los [casos individuales](fase-13a-pruebas.tsv)
y verificar el código, el guion y la lista de resultados con
`sha256sum --check --quiet docs/tareas/evidencias/fase-13a.sha256`.

## Alcance

Las propuestas y las decisiones proceden del guion local. No se
consultaron modelos ni se gastó saldo. El entorno denegó la apertura
de sockets Unix. Quedan sin acreditar el recorrido directo por HTTP
con PostgreSQL y la operación autónoma con inferencia. La selección
de pruebas cubre los 13 fallos, J33, J34 y sus regresiones cercanas.
La ejecución completa de Z01 y las demás tareas siguen aparte.
