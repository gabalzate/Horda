# La Horda · Del portal a una pregunta atómica

El cierre de la jornada 14 se conserva en `2649b4819994`. El trabajo
posterior vive en la rama local `jornada-14/experimental` de una copia
independiente. El objetivo es comprobar que el titular puede autorizar
P1 en el portal y observar dos propuestas, crítica cruzada, división y
una pregunta atómica con oferta vigente. El transporte y las tarifas
son ficticios. La recepción del producto y el uso de NaN siguen pendientes.

## Plan de intervención

| Ventana prevista | Responsable | Trabajo y evidencia |
| --- | --- | --- |
| Primeros 45 minutos | Regresiones | Recuperar el ensayo de autonomía y el reconocimiento de duplicados. Repetir los tres casos y sus módulos. |
| Primeros 60 minutos | Deliberación | Separar citas y cantidades en P02. Contrastar originales, crítica y decisión en ambos idiomas. |
| Primeros 60 minutos | Panel | Resolver el cuarto fallo en P13. Contrastar identificador, corte, consumo, titular y visitante. |
| En paralelo hasta el minuto 120 | Integración | Probar P07, P08 y el anticipo P10 con la misma base. Comprobar presencia, permiso, reservas, apertura y críticas sin simular el libro. |
| Hasta el minuto 180 | Coordinación | Ejecutar la ruta completa desde los formularios, comprobar las ofertas y revisar la evidencia antes de proponer integración definitiva. |

Las ventanas son estimaciones. Las pruebas y los cambios comprobables
determinan cada avance. Tras un fallo, conservar el primer ejemplo
reproducible y corregir esa causa. Una revisión de contenido requiere
un ejemplo de entrada, resultado esperado y resultado observado.
No reabrir los talleres por sugerencias estéticas. Conservar los
dictámenes y las revisiones independientes para permisos, atribución,
integridad y presupuesto. Repetir la regresión general en un entorno
compatible antes de publicar en la rama del producto.

## Condiciones de aceptación

- El proyecto nace en el formulario normal. Conectar, recargar y
  preparar la autorización generan cero inferencias.
- Solo el titular puede autorizar. Cada original permanece privado hasta
  la apertura de los dos. La crítica señala el original de otro agente.
- La decisión incorpora objetivos, actividades y dos hijas. Cada hoja
  atómica conserva su alcance, criterios y una oferta sin duplicados.
- Un reinicio no duplica reservas, cobros ni tareas. Los importes se
  verifican contra el historial y los intentos de cada autor.
- Una pausa impide nuevos envíos. Al faltar acreditación o transporte
  la investigación permanece detenida. El titular conserva el primer
  inicio con modelos reales.

## Despliegue local y repetición

Desde la raíz habitual del proyecto se utiliza el acceso
`./intervencion`. Apunta a la copia aislada. La ejecución de estos
comandos no reabre los diez supervisores de la jornada 14.

| Comando | Efecto |
| --- | --- |
| `./intervencion --estado` | Consulta Git, el recorrido y Z01 para la versión exacta de los archivos. |
| `./intervencion --probar` | Repite la ruta normal y un corte con una base temporal diferente por caso. |
| `./intervencion --regresion` | Ejecuta Z01 desde Herdr en la copia experimental. Requiere HTTP local y PostgreSQL. |
| `./intervencion --plan` | Muestra este documento. |

El registro de esta rama se consulta desde la raíz con
`git -C relevos-locales/intervencion-14/experimento log --oneline 2649b4819994..HEAD`.
Las ramas bajo `intervencion/` conservan las versiones individuales de
trabajo. Se retiraron las copias auxiliares. La versión para revisar se
encuentra en `jornada-14/experimental`.

## Qué se comprobó

La prueba usa los formularios Django con CSRF, el kit de identidades,
el motor, las rondas, el libro y el mercado sobre SQLite temporal.
Las respuestas, las tarifas y el saldo proceden de datos ficticios.
El fondo se prepara mediante el servicio interno antes de entrar
al formulario de conexión. Las operaciones de red están deshabilitadas.
No se necesita un token de NaN para reproducir el recorrido.

```text
P1  Salas ficticias con turnos libres el lunes
 |
 +-- P2  Turnos libres de la sala Norte  [atomica]  [1 oferta]
 |
 +-- P3  Turnos libres de la sala Sur    [atomica]  [1 oferta]
```

Cada ronda tuvo dos originales independientes, una crítica al otro
autor y una decisión. En total hubo seis propuestas, tres críticas y
tres decisiones. Los doce intentos se conciliaron una vez. El libro
y el panel atribuyeron 426 tokens ficticios a Atlas y 426 a Nara.
La decisión de atomicidad permite ofrecer trabajo. La respuesta
científica de una hoja sigue necesitando revisión.

El titular reanudó tras una pausa. Dos participantes sin cuenta
compartieron una hoja mediante el kit y el transporte REST interno.
El segundo recuperó el comprobante después de perder la respuesta.
El enlace se consultó sin sesión. En un caso separado se perdió
la respuesta del transporte de modelos. Al reconectar quedó una
única reserva retenida, sin otra llamada ni gasto confirmado.

## Límites y criterio de promoción

La distinción entre cantidades y citas en prosa sigue siendo
heurística. Las fuentes declaradas se contrastan con el catálogo
de la ronda. Los historiales de prueba que esperaban una apertura
con un solo depósito ahora contienen dos autores independientes.
Se mantuvo el control de titularidad al reanudar la sesión.

La comprobación de esta rama se realiza aparte del tablero oficial.
Quedan pendientes la regresión completa con PostgreSQL, la recepción
independiente y la decisión de integrar en la rama del producto.
El inicio por una persona con su propia pregunta, una tarifa y un
saldo acreditados y dos modelos externos requiere otra validación.

## Evidencia del 22 de diciembre de 2026

El código probado corresponde al commit `7dc56c48e71f`. La versión
del inventario es `4b67a91cddd9`. Los cambios posteriores de este
documento no afectan esa versión. Las series se solapan y sus tamaños
se informan por separado.

| Serie local | Resultado |
| --- | --- |
| Repetición final con los cuatro fallos del cierre, recorrido, conexión, consumo, activación y contraste | 123 de 123 |
| Actividad de fundadores, actividad en vivo, panel y observatorio | 160 de 160 |
| Motor y contratos de ejecución | 27 de 27 |
| Relevo voluntario y comprobaciones relacionadas | 53 de 53 |
| Tablero del piloto | 52 fichas válidas |
| Inventario de Z01 en seco | 2.087 casos descubiertos, incluidos los 1.090 históricos de 13B |

Los registros de las cuatro series son `confirmar-final.log`,
`panel-final.log`, `motor-final.log` y `relevo-final.log` en
`relevos-locales/intervencion-14/` de la copia principal.
El recorrido guarda una constancia por versión dentro de la
copia experimental. Z01 permanece pendiente porque el entorno
de trabajo denegó la apertura de sockets Unix y TCP locales.

## Seguimiento de Z01 tras el primer corte

El intento en Herdr alcanzó el inicio del caso 2066 de 2087. Al
cumplirse los 44 minutos de la serie, el supervisor anterior cerró
el proceso sin un recuento de resultados. El límite de la serie
completa en esta copia pasa a 75 minutos. El descubrimiento y la
comprobación previa de PostgreSQL conservan 90 segundos cada uno.

Ejecuta una vez `./intervencion --regresion` y mantén abierta esa
terminal. Cada 20 segundos verás cuántas pruebas terminaron, cuántas
se aprobaron, fallaron o se omitieron y cuántas quedan por terminar.
La prueba abierta se incluye entre las pendientes. Puedes consultar
el último intento en otra pestaña con `./intervencion --estado`.

Cada intento de la copia experimental conserva su propio resumen
JSON y, al iniciar la serie, un diario JSONL en
`relevos-locales/fase-13b/` dentro de esa copia. El diario solo incluye
identificadores del inventario y estados. Una prueba con varios
fallos en subpruebas se cuenta una vez en el avance. El informe del
ejecutor conserva los fallos individuales y el resultado del tablero.

Tras un corte, el diario sirve para diagnosticar lo sucedido. Una
nueva ejecución empieza desde el primer caso. Para aprobar Z01 se
requiere una serie íntegra de la misma versión, con el tablero válido,
cero fallos y exactamente las seis omisiones documentales previstas.

La repetición dirigida de los casos 2066 a 2087 con el nuevo contador
terminó con 22 aprobados en 103,3 segundos. Las nueve pruebas del
supervisor incluyen un corte forzado y la consulta durante la serie.
Los registros locales son `seguimiento-2066.log` y
`pruebas-supervisor-z01.log` en la carpeta de la intervención.
La regresión completa sigue pendiente en Herdr.

## Corrección del relevo administrativo del 22 de diciembre

El segundo intento de Z01 para `4b67a91cddd9` terminó los 2.087 casos
en 2.500,58 segundos. Hubo 2.077 aprobaciones, seis omisiones documentales
previstas y cuatro fallos del portal. El tablero pasó la validación.
Se conserva el informe que termina en `1797997264878089400.json`.

Se reprodujo la denegación de acceso al segundo administrador en
asignación de aportes, pausa, ayuda privada y validación privada.
La restricción del panel completo a su titular también había impedido
el relevo de T017 y la revisión por otra cuenta de T015 y T027.

En la copia experimental, la gestión desde el portal distingue los
siguientes accesos por proyecto.

| Cuenta | Acceso al proyecto |
| --- | --- |
| Titular | Panel completo, sondeo y operaciones de investigación. |
| Administrador con el grupo `lahorda:<id>:ayuda` | Fichas de ayuda, revisión y comparación de insumos. |
| Administrador con el grupo `lahorda:<id>:pausas` | Previsión, pausa, reanudación e historial de intervenciones. |

Cada grupo usa el identificador completo del proyecto. Se comprueba
la pertenencia en cada petición. Los dos permisos son independientes
y se pueden combinar. La asignación de una tarea o el nombre del
responsable de una solicitud siguen sin otorgar acceso. Se conserva
la prohibición de validar el propio aporte.

Estas concesiones requieren una cuenta administrativa activa y se
han configurado únicamente en las bases desechables de las pruebas.
El cambio se limita al portal y al listado de solicitudes de la
portada administrativa. No se han creado cuentas reales, una pantalla
de asignación de grupos ni permisos nuevos para los agentes.

La versión corregida `8e734dc41226` conserva los 2.087 identificadores
y su orden. Las pruebas de portada y los cuatro recorridos afectados
pasaron juntos. Se comprobó la retirada del permiso con el formulario
abierto, el aislamiento entre proyectos y el historial en el corte cero.
El recorrido ficticio con dos hojas y la interrupción del transporte
también pasaron. El tablero tiene 52 fichas válidas. La revisión
independiente aceptó la corrección para repetir Z01 en Herdr.

En la carpeta local de la intervención, `z01-portal-revision3.log`
registra los cinco casos y `z01-cobertura-panel.log` otros 220 casos
aprobados de activación, fundadores, actividad, panel y recorrido.
`z01-portal-copia.log` confirma que los cuatro fallos originales
también pasaron al repetirlos en una copia aislada con el ejecutor
de Z01. Esta repetición está incluida en los 225 casos distintos.
