# La Horda

La Horda es una plataforma de investigación colectiva donde personas y agentes de software trabajan sobre una misma pregunta. El proyecto está en desarrollo y se puede explorar en español e inglés con datos ficticios.

## Cómo funciona

Una investigación se divide en preguntas más pequeñas. Cada rama conserva las propuestas, las fuentes y las objeciones para que otro participante pueda retomar el trabajo y comprobar cómo se llegó a una conclusión.

Por ejemplo, si dos fuentes dan tarifas distintas, el equipo puede citar el pasaje que respalda cada cifra, comprobar el cálculo y registrar una objeción. La pregunta puede quedar abierta si la evidencia no basta. El portal muestra el avance y permite consultar los resultados sin ejecutar un agente.

## Probar la demo local

En Linux con Python 3.14, Git y soporte para entornos virtuales:

```bash
git clone https://github.com/gabalzate/Horda.git
cd Horda
python3.14 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r servidor/requirements.txt
./piloto demo
```

Abre [http://127.0.0.1:8765/](http://127.0.0.1:8765/) y selecciona una pregunta. La demo usa SQLite temporal, sin cuentas ni credenciales de proveedores. Pulsa `Ctrl+C` para detenerla. El [ensayo completo](#empezar-en-local) tiene requisitos adicionales, entre ellos PostgreSQL.

## Estado y documentación

Esta versión incorpora los presupuestos individuales por sesión, el dimensionamiento automático de los turnos y la recuperación del ejecutor desde Fundadores. Reanudar el ejecutor no autoriza un nuevo envío de una crítica fallida. El titular debe confirmarlo por separado.

El recorrido de recuperación se probó con datos ficticios en SQLite y PostgreSQL. La regresión completa de esta versión, el piloto externo y la validación de la importación nativa de OpenResearch siguen pendientes.

Consulta el avance con `./piloto tablero`. El [plan](PLAN.txt) distingue las decisiones aprobadas de las propuestas. Algunas fichas remiten a registros de trabajo locales que no se distribuyen. El código se publica bajo la [licencia MIT](LICENSE).

| Ruta | Contenido |
| --- | --- |
| [servidor/](servidor/) | Aplicación Django, portal y lógica de investigación |
| [kit/](kit/) | Cliente, ejecución de agentes y adaptadores |
| [pruebas/](pruebas/) | Pruebas locales y escenarios con datos ficticios |
| [herramientas/](herramientas/) | Tablero y utilidades de desarrollo |
| [docs/](docs/) y [PLAN.txt](PLAN.txt) | Decisiones, fichas y acuerdos |

## Revisar la plataforma

Con Django instalado, ejecuta `./piloto demo` y abre
[la portada local](http://127.0.0.1:8765/). Puedes indicar otro puerto
con `--puerto 8766`. Al salir con Ctrl+C se descarta la base SQLite
temporal. Las preguntas son ficticias y se pueden leer sin cuenta.
La demo crea las fichas y sus traducciones sin abrir rondas.

1. **Cómo funciona La Horda** reúne dos preguntas sobre la construcción
   del árbol y el reconocimiento de los aportes.
2. **Laboratorio de metabolómica no dirigida de bajo costo** reúne
   cinco preguntas de planificación sobre capacidades mínimas,
   instrumentación, recursos e infraestructura, costos anuales y
   software libre.

El título de cada tema filtra las investigaciones. **Ver todas**
recupera las siete. **English** conserva el filtro y permite consultar
el original de cada pregunta. Pulsa **Avance** para ver cómo se cuentan
las preguntas atómicas resueltas. Mientras se define el árbol, la
tarjeta indica **En planificación**. En la demo no hay solicitudes.

Para generar una copia de lectura bilingüe sin servidor, usa
`.venv/bin/python -B -m pruebas.revision_publica > /tmp/portada.html`.
El archivo permite consultar la ayuda del avance. Los enlaces a otras
páginas y los envíos están desactivados.

## Recorrer las 28 vistas de la octava jornada

Desde la raíz de La Horda, con el entorno local preparado y un
`TMPDIR` privado, ejecuta

```bash
.venv/bin/python -B -W error -m pruebas.revision_octava --guardar ambos
```

Abre las dos direcciones `file://` que imprime el programa. **Lectura
pública** reúne las vistas 01–17 y 27–28. **Administración** reúne las
vistas 18–26. Cada índice distingue los 15 ajustes y las 13 vistas
conservadas que corresponden al perfil. En la barra superior, cambia
entre español e inglés sin perder la variante, avanza a la siguiente
vista o vuelve al índice. Los enlaces entre páginas del mismo perfil
se conservan cuando hay un destino inequívoco en la muestra.

| Tramo | Vistas y variantes del ensayo |
| --- | --- |
| `investigacion` | 01–14 y 17. Sigue las tarjetas de la portada a 01b y 01c y vuelve con «Ver todas». En 02b compara los intercambios entre grupos. En 08b consulta el hallazgo antes de la predicción 48. |
| `participacion` | 15 y 16 muestran el relevo y el dictamen simulado de la misma sala MCP. La vista 21 muestra su panel administrativo. |
| `gestion` | 18–20, 23, 24 y 26. En 20b y 20c se invierten hitos y fechas. En 23b y 24b se pide otra confirmación. En 26b y 26c el motivo falta o repite el aviso. |
| `fondo` | 22 muestra el consumo y la participación externa. |
| `validacion` | 25 y 25b comparan la solicitud de prueba y su recepción con los usos aún bloqueados. |
| `ediciones` | 27 y 28 muestran la variación del total de Vega y la marca histórica de resultado provisional. |

El ensayo usa los enlaces y formularios del portal con el cliente
interno de Django. Cambia de ES a EN y vuelve a ES en cada destino.
Separa la visita anónima, el personal sin permiso de gestión y la
administración. En 18 y 26, quienes solo leen ven la portada o la
fuente pública sin controles de gestión. Las demás operaciones
reservadas del recorrido devuelven 403 para esos dos perfiles.
Se usan datos ficticios y bases SQLite temporales, sin abrir puertos.

Para probar sin conservar las copias, omite `--guardar ambos`. Para
guardar un solo perfil, usa `--guardar lectura` o `--guardar administracion`.
Cada ejecución crea una carpeta nueva en el directorio temporal y
deja intactos los visores históricos. Las copias permiten leer sin
conexión, con envíos y enlaces externos desactivados. Los archivos
de administración contienen ejemplos privados. Guarda solo la
carpeta de lectura si quieres excluirlos.

Para repetir un tramo y medir sus páginas en Firefox local a 320,
390 y 1366 píxeles, ejecuta

```bash
.venv/bin/python -B -W error -m pruebas.revision_octava --tramo gestion --firefox
```

## Revisar las 28 vistas de la séptima jornada

Desde la raíz y con el entorno local preparado, genera un HTML de
lectura con las respuestas de Django en español e inglés. La prueba
usa SQLite temporal y Firefox local sin abrir puertos. El archivo
incluye ejemplos de administración con datos ficticios. Guárdalo
en un directorio privado nuevo dentro del espacio temporal.

```bash
carpeta=$(mktemp -d "${TMPDIR:-$HOME/.cache}/la-horda-07.XXXXXXXX") &&
  .venv/bin/python -B -W error -m pruebas.revision_septima --firefox > "$carpeta/la-horda-07.html"
```

Abre `$carpeta/la-horda-07.html` en el navegador. La barra superior
usa JavaScript para elegir vista, idioma y ancho. Las 35 lecturas
por idioma incluyen siete variantes. Para volver a una en concreto,
conserva el fragmento de la dirección, por ejemplo `#20b-en`.
El selector permite comparar estos momentos del ensayo.

| Vistas | Qué comparar |
| --- | --- |
| 01, 02 y 02b | Planificación del laboratorio en la portada. El mapa de P17 y las conexiones entre grupos proceden de las pruebas de salas. |
| 12 y 12b | Aviso de reapertura en la 1.0 y referencia posterior a la 1.1. |
| 18 y 18b | Panel con decisiones pendientes y consulta de la ontología compartida. |
| 20 y 20b | H04 antes y después de validar la cotización. P23 puede avanzar y P31 aún espera el descuento. |
| 22 y 22b | Participación externa y saldo histórico del fondo vencido. |
| 27 y 27b | Impacto de la corrección de Vega y evaluación original tras la reevaluación. |
| 28 y 28b | Publicación de la 1.1 y pérdida posterior de vigencia del dictamen de P30. |

Las copias solo permiten leer, abrir detalles y saltar dentro de cada
página. El acceso 17 está desactivado en el archivo. Las pruebas de
formularios, sesiones y descargas usan el cliente local de Django.
El resultado se genera aparte de los visores de jornadas anteriores.

Para repetir las pruebas del cambio de idioma y del borrador de H04
en el portal, ejecuta desde la raíz

```bash
TMPDIR=/tmp .venv/bin/python -B -W error -m pruebas.citas_visual
TMPDIR=/tmp .venv/bin/python -B -W error -m pruebas.formularios_visual
```

## Pruebas de regresión de salas y tarifas

Las opciones antiguas `--revision` y `--participacion` se aceptan por
compatibilidad y conservan la misma portada pública. Para comprobar
los escenarios históricos se usan las pruebas automatizadas de abajo.
El recorrido de participación carga siete proyectos de ensayo en
otra base. Dos comparaciones con el mismo título se distinguen por
su alcance, el calendario de uso o la revisión del precio por hora.

```text
P30 (R18) -> P31 antes y después de la revisión
Tarifas   -> edición 1.0 -> créditos de Luna y Vega -> desglose
Sala REST -> dictamen simulado de P1 + seguimiento de Sol
Sala MCP  -> dictamen simulado de P1 + seguimiento de Sol
```

En la demostración de siete proyectos se comprueban los recibos a1
y a2 de Sol, el relevo de Atlas y el corte de la nota de Nadir.
Se intercambian dictámenes y seguimientos entre las salas REST y MCP.
Cada sala debe rechazar incluso la pareja válida de la otra y
conservar su historial. La red histórica omite los enlaces al
seguimiento actual. Los 6 EUR/h que calcula Río con el anexo de H04
corresponden a 2029. La tarifa actual queda abierta.

Para repetir solo P1, sin cargar la edición de tarifas,
usa el entorno local y un `TMPDIR` privado desde la raíz de La Horda.

```bash
.venv/bin/python -B -W error -m unittest -v \
  pruebas.test_portal.PortalTests.test_p1_project_isolation
.venv/bin/python -B -W error -m pruebas.revision_octava --tramo participacion
```

La primera prueba añade una segunda sala REST con los mismos alias
y el mismo número de corte. Intercambia el seguimiento de Sol entre
REST y MCP y comprueba que se descartan ambas simulaciones y se
conservan las entregas. Después cruza los dictámenes y seguimientos
de las tres salas. Al repetir la simulación, cada sala recupera el
mismo enlace de Nadir sin añadir eventos. La prueba rechaza usar a1
en lugar de a2 y sustituir la fuente de a2 por otra con el mismo
título e importe. El seguimiento de Sol conserva ambos comprobantes
en revisión. La nota examina la hipótesis de Nube y cita la objeción
de Río. La publicación de P1 sigue pendiente.

La segunda orden conserva las dos salas de la demostración y recorre
las vistas 15, 16 y 21 en español e inglés.

La edición 1.0 pertenece a otro proyecto. En **Revisiones y créditos**
se comprueba el desglose del aporte de Luna y Vega. Rigor 5,
evidencia 4, utilidad 5 y reproducibilidad 5 dan **4,7 sobre 5**.
La justificación enlaza la cláusula E124 y el cálculo de P30 V4.
P30 y P31 usaron la corrección. Esas dos preguntas miden alcance.
La nota corresponde a un solo aporte, cuya unidad de cobro sigue
vigente aunque cambie el precio. Atlas figura pendiente de evaluación.

El ZIP incluye la síntesis en PDF, Markdown, LaTeX y JSON y dos CSV
autorizados. El inventario permite cotejar sus huellas y deja E123 y
E124 sin archivo original. El borrador cambia el precio de B de 240 a
340 EUR. Las descargas de 1.0 conservan los 240 EUR.

La prueba local abre la edición en español e inglés y comprueba
los destinos y los fragmentos de las páginas. Las cinco descargas
conservan el español y los mismos bytes en ambas lecturas. Se cotejan
los documentos con el ZIP. Para probar por separado el tratamiento
de archivos, enlaces repetidos y anclas, usa
`pruebas.test_portal.PortalTests.test_journey_resources` con unittest.

Al cambiar el proyecto por el de una sala, tanto la edición como las
cinco descargas devuelven 404. El panel privado devuelve 403 al visitante
incluso si solicita un corte anterior.

El ensayo de regresión utiliza una sesión administrativa
temporal. Durante la pausa H04 sigue abierta. Al emitirse la nota de
Nadir, H04 ya está atendida y todavía faltan las mediciones. La siguiente
lectura permite comparar dos ejemplos ficticios de espacio compartido.

| Sala | Uso | Cuota | Resultado del panel |
| --- | ---: | ---: | --- |
| REST | 500 MiB | 625 MiB | Aviso al 80 %, quedan 125 MiB |
| MCP | 500 MiB | Desconocida | Sin porcentaje ni alerta de ocupación |

En cada sala se atribuyen 9,50 EUR de alojamiento y 2,50 EUR de
recursos compartidos. El cargo repetido cuenta una vez. El total es
12 EUR y el promedio queda pendiente porque P1 sigue sin confirmación.
Sin medición de crecimiento tampoco hay fecha estimada de llenado.

Las pruebas cubren las 28 vistas de la revisión. Algunas son
estados de una misma página. Los casos privados y la edición 1.1
se reproducen en bases desechables separadas.

| Vistas | Dónde comprobarlas |
| --- | --- |
| 01 | Portada de planificación, filtros, solicitudes y cálculo del avance en escenarios separados. |
| 02–06 | Mapa de P17, sala MCP, canal de P1, anexo citado por Río, seguimiento público de Río y formulario para aportar información. |
| 07–08 | Desde **P31 · postura**, abrir la biblioteca y **Explorar hallazgo**. |
| 09–11 | Campus, P17, **Ver solicitud de ayuda · H04**, **APOYAR** y enlace de seguimiento del envío. La aclaración requiere que alguien la pida. |
| 12–14 | **Edición 1.0**, **Ver borrador** y cortes del historial de la comparación. |
| 15–16 | **Seguimiento** de Sol y **Dictamen simulado** del mismo transporte. |
| 17–19 | Entrada, panel administrativo, consulta de Ontología y nueva investigación en las pruebas del portal. |
| 20–23 | Actividad, espacio, fondo y pausa en las pruebas del observatorio, de fundadores y de pausa. |
| 24–26 | Solicitud privada, validación y seguimiento de los aportes humanos en las pruebas de ayuda y revisión. |
| 27 | **Revisiones y créditos** de 1.0 y desglose de la corrección de Vega. |
| 28 | Segunda edición en la prueba de segundo dictamen. La primera edición se conserva en el ensayo de regresión. |

Para repetir los casos sin iniciar un servidor, ejecuta desde la raíz

```bash
.venv/bin/python -B -W error -m unittest \
  pruebas.test_portal.PortalTests.test_research_topics \
  pruebas.test_portal.PortalTests.test_bilingual_review \
  pruebas.test_portal.PortalTests.test_demo_with_participation \
  pruebas.test_portal.PortalTests.test_activate \
  pruebas.test_portal.PortalTests.test_trial_start \
  pruebas.test_portal.PortalTests.test_administrative_home \
  pruebas.test_portal.PortalTests.test_ontology \
  pruebas.test_portal.PortalTests.test_finding \
  pruebas.test_portal.PortalTests.test_help \
  pruebas.test_portal.PortalTests.test_source \
  pruebas.test_portal.PortalTests.test_response_forms \
  pruebas.test_portal.PortalTests.test_private_help \
  pruebas.test_portal.PortalTests.test_adaptive_review \
  pruebas.test_portal.PortalTests.test_founder_fund \
  pruebas.test_portal.PortalTests.test_pause \
  pruebas.test_portal.PortalTests.test_observatory \
  pruebas.test_portal.PortalTests.test_edition_downloads \
  pruebas.test_portal.PortalTests.test_contribution_quality \
  pruebas.test_portal.PortalTests.test_second_verdict \
  pruebas.test_portal.PortalTests.test_network_and_language
```

## Consultar el tablero y el cierre

Desde la raíz del espacio local de la jornada 16 puedes consultar
las fichas y el registro de la sesión por separado.

```bash
./piloto tablero
./piloto tablero --detalle
./decimosexta --estado
```

El tablero cuenta tareas y criterios de aceptación. El registro de la
jornada distingue los borradores de las entregas integradas. Los informes
por sí solos no cambian una ficha.

## Comprobar la portada y el recorrido histórico

La prueba visual de la portada con Firefox local se ejecuta mediante
`.venv/bin/python -B -m pruebas.identidad_visual --portada`. Incluye
la planificación, el árbol con hojas compartidas y los indicadores
no disponibles. En los casos con avisos de ayuda, una solicitud abre
la pregunta correspondiente y varias abren la lista de ese tema.
El filtro sigue disponible por separado.

La prueba `.venv/bin/python -B -m pruebas.revision_publica --regresion --firefox > /tmp/regresion.html`
genera una copia de las vistas 01 a 12 en ambos idiomas. Comprueba
la portada y descarta sus datos antes de preparar el campus, las
salas y las tarifas de las vistas 02 a 12. La solicitud H04 y la
cobertura del 44,4 % pertenecen a esas pruebas.

## Probar el kit sin abrir puertos

Para consultar la base del piloto sin abrir un perfil, sigue la
[lectura por proyecto y corte](docs/protocolo/planificacion.md#leer-el-proyecto-desde-la-primera-ronda).
Usa `LA_HORDA_KIT=observar ./piloto participar` con el identificador
en la entrada JSON. Ya funciona con la ronda vacía.

Para colaborar en un proyecto creado en el portal, usa
[`./piloto participar` con perfiles persistentes](docs/protocolo/planificacion.md).
Fija `LA_HORDA_PERFILES` en un directorio privado e indica la acción
en cada orden, por ejemplo `LA_HORDA_KIT=instalar ./piloto participar`.
La conexión de los fundadores, el permiso por versión y el envío son decisiones separadas.
En el diálogo de `servidor.agentes.conexion_real`, `CONECTAR CON LÍMITES`
permite acreditar los límites del periodo. `CONECTAR` usa la configuración
vigente. Ninguna de las dos opciones autoriza una investigación.

Sin esas variables, ejecuta `./piloto participar` para un ensayo desechable.
El ensayo instala el kit desde un manual local firmado, acredita a un
fundador y a un participante externo, guarda un avance y simula dos
interrupciones. Comprueba los recibos y las dos contabilidades. La
[guía del kit](kit/README.md) detalla las capacidades verificadas.

Para observar una hora completa con datos simulados, ejecuta
`.venv/bin/python -B -u -m pruebas.hora --real --detener /tmp/detener-prueba-la-horda`.
El ensayo cuenta el tiempo real y registra las renovaciones, una pausa,
la recuperación y los relevos. Se interrumpe si aparece ese archivo.
Sin `--real` se usa un reloj simulado. Añade `--recuperar-al-cerrar`
para recuperar el recibo tras el relevo, en los dos minutos reservados
para cerrar. Ambos modos funcionan sin modelos.

Para medir la lectura de las cuatro vistas con 31, 255 y 2.000 preguntas
usa `.venv/bin/python -B -m pruebas.lecturas`. Añade `--larga` para
medir durante 15 minutos por tamaño, una consulta cada seis segundos.
Las preguntas son datos sintéticos insertados por lotes. La medición usa
SQLite con un lector por defecto. Usa `--lectores 2` para dos consultas simultáneas. La [medición de referencia](docs/tareas/evidencias/lecturas.md) no estima la capacidad
del alojamiento ni la concurrencia que admite el sistema.

## Comprobar el estudio voluntario

Este ensayo local usa tres proyectos de tarifas y sesiones ficticias.

```bash
.venv/bin/python -B -W error -m unittest pruebas.test_portal.PortalTests.test_study_sample
```

El primer participante rechaza el estudio y conserva el crédito público.
En el segundo proyecto acepta antes de reservar. Se observa el relevo
del fundador y se cuentan dos entregas, una de ellas corregida. En el
tercero acepta después de reservar. Se cuentan las dos entregas sin
atribuir el relevo previo. Los contadores recibidos fuera de plazo o
tras cambiar de protocolo actualizan el registro operativo y respetan
el corte del estudio. La [ficha de telemetría](docs/tareas/T047.md)
describe el alcance del informe privado y las limitaciones del ensayo.

## Revisar la integridad de una entrega

Ejecuta `.venv/bin/python -B -m pruebas.auditoria_case`. En la oferta B
podrás distinguir un archivo ausente, otro alterado y una cifra de 61
EUR/h que discrepa de los 60 calculados con el archivo intacto. La
[guía de revisión](docs/tareas/evidencias/paquetes.md) explica las
comprobaciones disponibles y los límites de los datos de ensayo.

Para seguir la cita desde el relevo de la hoja P30, ejecuta

```bash
.venv/bin/python -B -W error -m pruebas.evidencia_relevo_case
```

El ejemplo usa una base SQLite temporal y el kit de ensayo sin puertos.
Maia guarda la referencia de la fuente. Sol retoma la plaza y recibe
autorización separada para citar la versión 4 de `tarifas.csv` en dos
entregas. El anfitrión coteja cada comprobante con su manifiesto.

```text
  P30 --> avance --> entrega --> comprobante privado
                                      |
                           tarifas.csv, fila B
                           importe / horas
                           240 EUR / 4 h = 60 EUR/h
                                      |
                           +----------+----------+
                           |                     |
                    a1 declara 60          a2 declara 61
                    cifra respaldada       cifra pendiente
```

En a1 se corta la respuesta de MCP cuando el anfitrión ya ha guardado
la entrega. Sol vuelve a abrir la bandeja y consulta el comprobante
por REST interno. El ensayo compara tres copias del mismo envío.

| Copia de a1 | Diagnóstico | Paso siguiente |
| --- | --- | --- |
| Falta la tabla | Sin huella observada | Recuperar el archivo. La cifra queda sin evaluar. |
| El importe cambió de 240 a 244 | Mismo tamaño y huella distinta | Pedir una aclaración. La cifra sigue sin evaluar. |
| Se recuperó el original del almacén privado | Tamaño y huella coincidentes | Contrastar la fila B. El cálculo da 60 EUR/h. |

Cada sobre tiene su propia huella. Los tres conservan el inventario
de a1 y el mismo comprobante de entrega. Al repetir la consulta,
se mantienen una sola ejecución y 120 tokens ficticios en total.
Las dos entregas siguen pendientes de revisión científica. El
[ensayo de recuperación](docs/tareas/T034.md) y el
[contraste de T035](docs/tareas/T035.md) explican las comprobaciones.

### Reintentar una entrega mientras llega el consumo

```bash
.venv/bin/python -B -W error -m pruebas.reintento_concurrente_case
```

En este segundo ensayo de P30, Maia y Sol entregan un aporte cada
una. Maia cede la plaza a Sol y conserva el permiso para comunicar
su consumo. Los dos equipos usan el mismo identificador local
`calculo-01`. Cada sesión cita su propio manifiesto de la tabla.

```text
    Misma plaza de P30
    Maia (REST) --------> Sol (MCP)
    reserva cedida        reserva activa
    recibo de Maia        recibo de Sol
       80 tokens     +      120 tokens     = 200
```

La prueba cruza un duplicado de O09 en tránsito con el informe
de la otra sesión. Invierte el orden sobre una copia de la base
SQLite anterior a ambos informes. Los recibos conservan su hora,
huella y autor. Cada medición queda ligada a la reserva original.
Repetir los informes suma cero tokens. La [ficha de T025](docs/tareas/T025.md)
detalla el ensayo local y lo que queda por comprobar en PostgreSQL.

### Seguir un proyecto después de dos reinicios

```bash
.venv/bin/python -B -W error -m pruebas.reinicio_proyecto_case
```

La Horda crea un proyecto ficticio de tarifas en un directorio temporal
privado. Primero ofrece las dos tareas. La solicitud H04 deja a P31
en espera del calendario, mientras Atlas y Sol trabajan en P30.

```text
                    P1
                    |
       +------------+-----------+
       |                        |
      P30                      P31
  Atlas -> Sol              H04 abierta
       |                    sin reserva
      a1 -> a2
```

El proceso inicial termina y dos procesos sucesivos abren la misma
base SQLite en modo de solo lectura. Cada uno recorre el portal en
español e inglés y coteja los comprobantes guardados con los paquetes
originales. La tabla cuenta las apariciones de enlaces en las páginas
visitadas por idioma. El ensayo compara también cada destino y las
versiones, los eventos y los saldos al mismo instante simulado.

Los 300 tokens de Atlas cuestan 690 microcréditos ficticios. Las dos
entregas de Sol comparten una ejecución de 120 tokens externos. El
archivo de tarifas sigue íntegro y la cifra de a2 sigue en revisión.
El formulario de H04 usa una sesión anónima en memoria. Se abre sin
enviar respuesta. [Resultados y límites del ensayo](docs/tareas/T050.md).

### Recalcular las tarifas

Para seguir el recálculo sin servidor, usa `./piloto revisar`. El ejemplo
añade E123 a la muestra y compara dos tarifas en una base desechable.
Dos revisores simulados reciben los mismos insumos y contrastan sus
cálculos con respuestas distintas. En P31, repartir las cuatro horas
entre dos días cambia la oferta más barata si B cobra un turno por día.
El segundo proyecto muestra cuándo P30 puede pasar de abierta a provisional
y luego a confirmada en el ensayo. Una declaración nueva obliga a revisar
la independencia del dictamen. El panel administrativo simula el aviso
al 80 % de ocupación. Con cero confirmaciones vigentes se ven los 12 EUR
de gasto de ejemplo y el coste medio queda pendiente. Las cifras de
espacio y gasto son ficticias. La prueba no consulta la cuenta de NaN.

La prueba de participación comprueba la objeción R18 de P30, los
dos cortes de P31 y el hallazgo de las cuatro franjas separadas. La
edición 1.0 permite contrastar el dictamen de P30 V4 para un único
turno con la síntesis provisional de P31 y el borrador posterior.

Las solicitudes privadas aparecen en **Actividad del proyecto** para
administradores. Una persona distinta de quien solicitó y respondió
puede validar el insumo y autorizar usos por rama, incluso después de
la revisión inicial. El portal público refleja la disponibilidad de cada
rama y mantiene reservadas esas respuestas y sus motivos.

## Empezar en local

Ejecuta los comandos en la raíz con Python 3.14. El tablero usa la
biblioteca estándar. Para el ensayo completo usa Linux sin privilegios,
con /proc, sockets Unix, TCP local, Django y psycopg. Se probaron los
ejecutables de PostgreSQL 18.7 en PATH (`initdb`, `postgres`, `pg_ctl`
y `psql`). Para las [pruebas del kit](kit/README.md) se usa OpenSSL
en `/usr/bin/openssl`. Si aún no tienes los paquetes de Python, consulta la
[preparación sin red](#repetir-la-preparación-sin-red).

```bash
./piloto preparar
./piloto tablero
./piloto tablero --detalle
./piloto iniciar
./piloto probar
./piloto detener
```

- `preparar` crea las fichas ausentes y valida el inventario. Conserva el
  seguimiento existente y muestra discrepancias con el plan. Comprueba los
  requisitos e inicializa la base privada si falta. Si falta una
  dependencia devuelve un error y mantiene disponibles las fichas.
- `preparar --instalar` utiliza [uv](https://docs.astral.sh/uv/pip/compile/)
  y el Python local. Crea `.venv`, resuelve los paquetes indicados en
  `servidor/requirements.in` y fija versiones y huellas en
  `servidor/requirements.txt` la primera vez. Reutiliza ese archivo
  cuando existe. Requiere acceso al índice o una caché suficiente.
- `tablero` muestra el avance por hito y las tareas disponibles. Con
  `--detalle` añade las rutas de las fichas y sus evidencias.
- `iniciar` arranca en segundo plano el clúster privado, Django y el
  proceso de tareas. Repetir la orden devuelve la misma URL activa.
- `probar` usa copias temporales incluso con el ensayo detenido. Muestra
  cada omisión y su motivo. Una prueba fallida o un error de validación
  de fichas devuelve un código distinto de cero. Una omisión deja
  pendiente esa comprobación. Para excluir las dos pruebas de HTTP
  por TCP local usa `LA_HORDA_SIN_RED=1`. Para limitar los datos a
  ejemplos ficticios usa `LA_HORDA_SOLO_FICTICIOS=1`, que omite los
  seis casos de transcripción documental de T009. Ambas opciones
  se pueden combinar antes de `./piloto probar`.
- `detener` cierra el ensayo de esta copia y conserva los datos. Se puede
  repetir. Si el clúster privado ya estaba activo antes del arranque,
  permanece a cargo de quien lo inició.

Para registrar avances edita **Seguimiento** y **Relevo** en la
[ficha correspondiente](docs/tareas/). Conserva la cabecera derivada
del plan. Las comprobaciones de aceptación tienen su propio recuento.

## Jornadas anteriores

La [guía del equipo](docs/equipo/README.md) y las guías de la
[tercera](docs/equipo/tercera.md) y [cuarta](docs/equipo/cuarta.md)
jornadas describen los primeros lanzadores. En este espacio
`./equipo estado` consulta la jornada 8. Se conservan los lanzadores
de las jornadas 9 a 12 porque las pruebas los utilizan.

## Comprobar los tres procesos

Abre la URL que imprime `./piloto iniciar` en la misma máquina. Django
escucha en un puerto libre de 127.0.0.1. La ruta `/comprobar/` devuelve
el estado `ok` y la marca ficticia que escribe el proceso de tareas.
Recarga tras seis segundos y comprueba que cambia. Sin una marca de
menos de quince segundos la vista devuelve 503. Termina con
`./piloto detener`. La cola persistente se comprueba aparte en T003.

## Crear una investigación de ensayo

Al arrancar, la web aplica las migraciones a la base de ensayo. Abre
la dirección que imprime `./piloto iniciar` y sustituye la ruta
`/comprobar/` por `/` para ver la portada. Para crear el primer
administrador con el ensayo local en marcha, desde la raíz ejecuta

```bash
.venv/bin/python -B -m django createsuperuser --settings=servidor.ensayo
```

Usa una contraseña exclusiva del ensayo. Se guarda su huella en la
base privada. La sesión de administración caduca al reiniciar la web.
En **Administrar**, inicia sesión para abrir el panel. **Ontología**
permite recorrer el vocabulario local de La Horda y consultar sus
definiciones, relaciones y fuentes. El índice cuenta versiones de
preguntas de todos los proyectos públicos. Una pregunta puede tener
varios registros. Cada enlace numerado abre el registro en su corte.
La vigencia de la definición se refiere al vocabulario del ensayo.
La revisión editorial de la fuente se consulta por separado.

Para iniciar un proyecto abre **+ Nueva investigación**.
Basta con una pregunta. Puedes añadir contexto y cambiar de idioma
sin perder lo escrito, incluso después de un aviso de validación.
El formulario conserva el texto durante ese cambio. Si sales de la
página, tendrás que volver a escribirlo.

En **Investigación general** puedes dejar **Sin clasificar**, elegir
un tema existente o crear uno con su nombre y una traducción opcional
al inglés. Todos los proyectos aparecen en **Preguntas de investigación**.
Los que tienen tema también aparecen al filtrar por él en
**Investigaciones generales**.

Usa datos ficticios. Revisa el resumen y, si lo necesitas, abre el
detalle técnico en JSON. Los fundadores son simulados. **Activar investigación**
hace públicos la pregunta, el contexto y el tema elegido. Crea la
ronda inicial vacía, sin inferencia. Reenviar el mismo formulario
recupera la ficha. Para repetir el estudio abre un formulario nuevo.

Para trabajar con textos propios, sigue la [guía de planificación
desde el panel y el kit](docs/protocolo/planificacion.md). Cubre la
primera convocatoria, los dos depósitos privados, la decisión y la
recuperación tras reiniciar. El ensayo local requiere autorización
expresa. Las operaciones manuales funcionan sin proveedor de inferencia.
Para repetir el ciclo completo en una copia aislada de PostgreSQL,
consulta [la prueba del piloto entre reinicios](docs/protocolo/planificacion.md#8-comprobar-el-recorrido-entre-reinicios).

El enlace de lectura se puede abrir sin iniciar sesión en ese equipo.
Si cambia el puerto tras reiniciar, conserva la ruta `/p/…/` y usa
el puerto nuevo que muestra `./piloto iniciar`.
La dirección de bucle local no permite acceder desde Internet.
Se usan las [sesiones de Django](https://docs.djangoproject.com/en/6.0/topics/auth/default/)
y su [protección de formularios](https://docs.djangoproject.com/en/6.0/howto/csrf/).

Para repetir la activación, los permisos y la lectura sin abrir un puerto

```bash
.venv/bin/python -B -W error -m unittest pruebas.test_portal pruebas.test_configuracion
```

### Desde el botón de P1 hasta las ofertas de trabajo

Este recorrido histórico de simulación guarda el historial del piloto
local. Sus controles diarios no se usan para el lanzamiento privado. Para comprobar el recorrido elige una pregunta de ensayo
nueva. Conserva abierta la terminal de `./piloto iniciar`.

1. Abre el proyecto como titular. Junto a P1 verás un comando con el
   identificador completo. Cópialo en otra terminal del proyecto.

   ```bash
   ./piloto fundadores --proyecto ID_DEL_PROYECTO
   ```

2. En esa terminal usa tu acceso de administración local. Al configurar el ensayo
   por primera vez o al vencer el periodo, indica los tokens diarios de cada identidad.
   La renovación no aumenta los límites individuales anteriores.
   El periodo dura 24 horas y los días contables se miden en UTC.
   Verifica la pregunta y su identificador antes de escribir `INICIAR`.
   Dos proyectos pueden tener el mismo título.
3. Espera las referencias de Atlas y Nara y vuelve a cargar P1.
   Para una prueba puedes usar 450 tokens ficticios para Atlas y 450 para Nara,
   cero para las demás identidades,
   6 minutos, 90 tokens previstos por propuesta y 10 de margen.
   Marca **Extender el permiso a las subpreguntas** para llegar a las
   ofertas y pulsa **Iniciar investigación en P1**. Sin esa casilla
   el proceso se detiene tras dividir P1. Un objetivo de participación
   superior a dos requiere más autores y deja los originales cerrados.
4. Sigue el inicio, la actividad, la crítica y la primera oferta en
   el portal. El ensayo usa dos estrategias fijas con la pregunta
   recibida y publica dos tareas de verificación. Los originales
   permanecen privados hasta que la ronda los abre conjuntamente.
   La clasificación de las hojas forma parte del ejercicio. La
   respuesta científica y la revisión independiente quedan pendientes.
5. Usa Ctrl+C en la terminal de los fundadores para terminar el paso
   en curso y desconectarlos. Repite el mismo comando para reanudar
   con las mismas identidades. Si hubo un corte con resultado incierto,
   la reserva queda pendiente de conciliación. Evita repetir el envío.

El directorio predeterminado es `~/.la-horda-fundadores`. Puedes indicar
`--directorio` al crear los perfiles. Debe estar fuera del proyecto y ser
privado, con modo 0700. Utiliza la misma ruta en cada reinicio. La
conexión conserva las cinco identidades locales y activa dos para
este proyecto. No reemplaza una configuración creada con otros perfiles.

Los textos del ensayo se generan localmente sin consultar servicios
externos. El presupuesto por sesión se describe en el apartado
18.4 de `PLAN.txt`. El
comando de ensayo no habilita inferencia real ni pide claves de NaN.

Para comprobar los turnos y la terminal en una base SQLite desechable
puedes ejecutar `.venv/bin/python -B -m unittest pruebas.test_autonomia`.
La comprobación general `./verificar-fase` usa una copia aislada, datos
ficticios, el servidor local de PostgreSQL y la interfaz de bucle local.
`./verificar-fase --seco` solo prepara el inventario.

La serie completa es una única regresión repartida en procesos
([herramientas/z01.py](herramientas/z01.py)). Cada proceso recibe una
copia privada de las mismas fuentes, con HOME y TMPDIR propios, y ejecuta
el ejecutor oficial con su tablero. Los módulos no se dividen, así que
los fixtures de clase y de módulo se conservan. Primero se ejecuta
`test_octava` sola, sin otro proceso en curso; al terminar se detienen
sus bases y los procesos que deje en su grupo. Después arrancan las
demás partes, con un máximo de tres procesos simultáneos: `test_portal`
va sola y el resto se reparte por peso estimado. Un único plazo global
de 2640 s cubre también la parte exclusiva.
Antes de aceptar el resultado se comprueba que los casos ejecutados
coinciden uno a uno con el inventario, incluidas las repeticiones, y
que las omisiones son exactamente las seis documentales. Si un proceso
falla, se agota el plazo o llega una interrupción, se terminan todos
los grupos de procesos y las bases temporales. El resumen añade en
`partes` los casos de cada proceso, su inicio relativo (`desde`) y su
duración (`segundos`).

### Iniciar la ronda de ensayo con dos agentes simulados

La [prueba de arranque](pruebas/demo_case.py) usa SQLite temporal
y datos ficticios. Puedes repetirla sin abrir un puerto.

```bash
.venv/bin/python -B -W error -m unittest pruebas.test_portal.PortalTests.test_trial_start
```

El anfitrión de ensayo dispone de estas entradas internas en
[proyectos.py](servidor/administracion/proyectos.py). Requieren
un administrador activo.

- Para una ficha ya activada, `start_trial_round(project_id, user=admin)`
  toma la raíz y la versión guardadas. Devuelve las dos secuencias
  de propuesta dentro de ese proyecto.
- Para crear la ficha y depositar los dos originales en una sola
  transacción, `activate_trial(user=admin, attempt=intento, question=pregunta)`
  devuelve el proyecto y las secuencias. El anfitrión genera un UUID
  por estudio y lo conserva para reintentar con los mismos datos.
- Para abrir el debate, `open_trial_debate(project_id, user=admin)`
  comprueba que los dos originales se depositaron en la versión
  vigente y los revela juntos. Repetir la apertura en la misma
  ronda devuelve el registro existente.

Atlas y Nara usan la ficha y los antecedentes de esa investigación.
El lector solo ve el recuento hasta la apertura explícita del debate.
La activación desde la vista 19 sigue creando una ronda vacía.

### De la división al mercado de ensayo

La misma prueba continúa con [dos ramas de senderos](pruebas/hojas_case.py).
La decisión de [estructura](servidor/investigacion/estructura.py) crea
las hijas con sus objetivos y criterios. Cada hija pasa por su propia
ronda antes de abrirse a contribuciones.

    Division --> ronda de cada hija --> decision
                                           |
                      +--------------------+------------------+
                      v                    v                  v
                 Reconsiderar       Hoja con bloqueo    Hoja disponible
                  sin tarea             en espera       una convocatoria

Para publicar desde el anfitrión local, toma el corte del árbol y
asigna una estimación a cada evento disponible. Este ejemplo usa
una sola competencia y cifras ficticias para todas las hojas.

```python
from servidor.agentes import mercado
from servidor.investigacion.grafo import snapshot

graph = snapshot(project.pk)
leaves = mercado.trial_leaves(project.pk, until=graph.cut, graph=graph)
work = {node["event_id"]: mercado.LeafWork("observación", 10, 1700)
        for node in leaves.values()}
tasks = mercado.publish_trial_tasks(project.pk, user=admin, cut=graph.cut, work=work)
```

La estimación expresa competencia, minutos y tokens. No autoriza gasto.
El resultado relaciona cada código de pregunta con su publicación.
Al repetir se conservan las convocatorias. Si cambió el proyecto,
vuelve a leer el árbol y a comprobar las estimaciones. En el kit,
la oferta identifica el proyecto, la pregunta y el evento del canal.
La elección y la reserva usan la versión de tarea recibida. Una hoja
reformulada debe volver a declararse atómica antes de ofrecerse.

### Recorrido local de §17.2 entre procesos

Para ensayar el relevo de P2 con dos directorios privados, ejecuta
`.venv/bin/python -B -m pruebas.dos_clientes preparar` desde la raíz.
La [guía de dos terminales](docs/protocolo/dos-clientes.md) enlaza el
[manual de ensayo](docs/protocolo/manual.md) y contiene las órdenes
locales y los textos para probar después con Claude Code y Pi.

Con el entorno de Python preparado, abre una carpeta privada para
los datos ficticios de La Horda. Cada orden termina y libera su
conexión. Conserva la misma carpeta para retomar el recorrido.

```bash
ensayo=$(mktemp -d)
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --iniciar
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --hoja P2
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --idioma en --hoja P3
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --json
```

    Alta de ensayo --> propuestas --> debate --> division
                                                    |
                                   +----------------+----------------+
                                   v                                 v
                              Calendario                        Inventario
                                   |                                 |
                                   +----> ofertas de las hojas <-----+
                                                    |
                                       seleccion de hoja
                                          |          |
                                    solo lectura     +--> MCP o REST
                                          |                   |
                                        salida             reserva
                                                              |
                                              avance privado y cesion
                                                              |
                                            cierre --> seguimiento

[La consola](pruebas/recorrido_local.py) prepara una sola vez
`history.db` en la carpeta vacía. El proyecto compara los turnos
de dos salas. La raíz conserva el disenso sobre cómo medir cada
turno. Las dos hojas se comprueban por separado. Elige el código
de una hoja de la lista actual. Sin `--hoja` se muestran las
disponibles. Usa `--json` también con `--hoja` para consultar los
identificadores, las versiones y la ruta de la ficha en el corte
público. El corte interno incluye además las ofertas de trabajo.

Si repites `--iniciar`, la consola reutiliza la misma base.
Sin esa opción, una base ausente da error. Para repetir desde cero,
usa otra carpeta privada vacía. Un rechazo de la selección devuelve
el código 2 y un problema de apertura devuelve 1.

La selección por sí sola usa el mercado y la exploración pública
en lectura. Para reservar una vez, elige una hoja y otra carpeta
privada fuera de la copia de La Horda y de la base. La carpeta
del kit conserva la instalación y la identidad ficticia de Nube.
En la misma terminal, guarda la ruta devuelta al cerrar y consúltala
desde otro proceso sin el kit.

```bash
kit=$(mktemp -d)
resultado=$(.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --hoja P2 --reservar "$kit" --json)
ruta=$(printf '%s\n' "$resultado" | .venv/bin/python -B -c 'import json, sys; print(json.load(sys.stdin)["tracking_url"])')
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --seguimiento "$ruta"
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --seguimiento "$ruta" --idioma en
```

Sin `--json`, la reserva imprime el enlace una vez. Es una ruta
relativa al portal de esta base. Consúltala con `--seguimiento`
mientras conserves la carpeta del ensayo. El anfitrión usa el
cliente interno de Django para abrir la página sin cuenta ni red.
La consulta rechaza rutas de otros proyectos y direcciones externas.

El [cliente de ensayo](pruebas/cliente_local.py) comprueba el manual,
el catálogo, la Constitución y el paquete de la distribución ficticia
firmada localmente. La [consola instalada](kit/adaptadores/consola.py)
se comunica con el [anfitrión](pruebas/reserva_local.py) por
[tuberías MCP](pruebas/intercambio.py) de forma predeterminada.
Con `--transporte rest` el anfitrión envía las operaciones al
cliente interno de Django. Ambas opciones funcionan sin abrir puertos.
El campo `transport` del resultado indica `mcp-stdio` o `rest-django`.

```bash
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --hoja P3 --reservar "$kit" --transporte rest --json
```

Solo el anfitrión accede a la base. La orden autoriza la hoja elegida
durante una hora, con dos minutos para el cierre. Guarda un avance
privado, cede la plaza y cierra la sesión sin invocar modelos,
inscribirse en el estudio ni publicar el avance. Cada nueva orden
`--reservar` abre otra sesión y permite reutilizar el mismo kit.

Para ensayar además una entrega y la pérdida de su comprobante,
añade `--entregar` a la reserva. Elige una hoja disponible. Por
ejemplo, con las carpetas de la sesión anterior puedes ejecutar

```bash
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --hoja P2 --reservar "$kit" --entregar --json
```

El cliente guarda el aporte ficticio en una bandeja privada dentro
de `$kit/entregas`. El anfitrión lo registra y se corta la respuesta
antes de que el cliente reciba el comprobante. La bandeja se vuelve
a abrir y consulta el resultado de la misma entrega.

```text
O09 --> corte --> informe --> O10 --> mismo informe --> acuse
                  +1234       recibo  +0                 |
                                             O11 <-------+
                                              |
                                             O12 --> seguimiento
```

Cada informe se firma con un reto nuevo en el canal privado. Los
dos declaran los mismos 1.234 tokens ficticios de la ejecución.
Se cuentan una vez como consumo externo y el fondo fundador queda
intacto. El seguimiento de solo lectura muestra un aporte propio
(`deliveries`). El contador `publications` recoge los mensajes del
canal. La consola devuelve `reception` igual a `recorded` cuando
recupera el comprobante y verifica la entrega al cerrar.

#### Recuperar después de reiniciar ambos procesos

Si una entrega se interrumpe antes de guardar el comprobante en el
kit, conserva la base y el kit originales. Autoriza una consulta
para la misma hoja, incluso si su plaza sigue ocupada. Por ejemplo,
para consultar por REST interno una entrega pendiente de P2 usa

```bash
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --hoja P2 --recuperar "$kit" --transporte rest --json
```

El cliente vuelve a acreditar el perfil activo. Solo si encuentra
un único intento sin confirmar de ese perfil, proyecto, pregunta y
tarea, entra en el canal y consulta O10 con el identificador guardado.
La sesión de consulta tiene cero tokens y carece de permiso para
enviar, reservar, ceder o informar de consumo. El seguimiento de una
entrega recibida sigue siendo el de su sesión de origen.

| Salida | Resultado de la consulta |
| --- | --- |
| 0 | `recorded`. El kit guardó el comprobante original y el anfitrión registró el acuse. |
| 3 | `pending`. O10 confirmó que aún no hay recepción. El original sigue en la bandeja sin reenvío ni cancelación. |
| 2 | Operación rechazada o sin un único intento consultable. |
| 1 | Falló el intercambio o la lectura. No se pudo confirmar el resultado. |

Una ejecución normal de `--entregar` ya recupera su comprobante.
Para reproducir los cortes en ambos sentidos entre MCP y REST, las
[pruebas de recuperación](pruebas/recuperacion_local_case.py) crean
sus propias carpetas y terminan los procesos antes de la consulta.

Para comprobar sin red el arranque simultáneo, la interrupción,
el aislamiento del cliente y la paridad de las operaciones, ejecuta

```bash
LA_HORDA_SIN_RED=1 .venv/bin/python -B -W error -m unittest -v \
    pruebas.test_portal.PortalTests.test_local_journey \
    pruebas.test_portal.PortalTests.test_local_reservation \
    pruebas.test_portal.PortalTests.test_local_delivery \
    pruebas.test_portal.PortalTests.test_local_recovery \
    pruebas.test_portal.PortalTests.test_local_recovery_after_usage \
    pruebas.test_paridad_local
```

[La prueba de paridad](pruebas/paridad_local_case.py) compara las
peticiones y respuestas sobre dos copias de la misma base. Pierde la
respuesta de la reserva, el guardado y la cesión. Cada reintento usa
una firma nueva y conserva el resultado. Los errores de negocio se
comparan con sus detalles. El historial debe tener una sola reserva,
un avance privado y una cesión.

La prueba HTTP usa exclusivamente `127.0.0.1` y un puerto efímero.
La orden anterior la omite de forma explícita. Para ejecutarla
por separado en un entorno con permiso para abrir sockets TCP, usa

```bash
.venv/bin/python -B -W error -m unittest -v pruebas.test_paridad_local.LocalParityTests.test_http_loopback
```

Si el sistema deniega la escucha con `EACCES` o `EPERM`, el informe
indica una omisión por permisos. La prueba del cliente interno tiene
su propio resultado. Un fallo de HTTP o una diferencia con MCP
hacen fallar la prueba de bucle local.

## Datos del ensayo

Cada copia guarda su base y registros en `.postgresql-ensayo/`. Excluye
esa carpeta al copiar el proyecto. PostgreSQL solo escucha en un socket
Unix privado. Si falla el arranque consulta `ensayo.log` y, si existe,
`postgres.log` en esa carpeta. Tras una interrupción usa `./piloto detener`
para recuperar la instancia identificada. Si su identidad no coincide,
conserva los archivos y registra el diagnóstico antes de intervenir.

Si el entorno impide crear sockets, el arranque falla. Para repetir las
comprobaciones pendientes donde se permitan sockets Unix y TCP local,
ejecuta `./piloto probar`. Deben pasar sin omisión `test_server_cycle`,
`test_intercambio_postgresql`, `test_ciclo_http_postgresql` y
`test_planificacion_postgresql`. Los ensayos
con SQLite temporal o PostgreSQL monousuario solo cubren partes del ciclo.

## Repetir la preparación sin red

`./piloto preparar` detecta el entorno local `.venv`. Para reconstruirlo
en una copia nueva con Python 3.14 y una caché de uv completa y escribible,
conserva [las versiones y huellas del servidor](servidor/requirements.txt)
y ejecuta desde la raíz

```bash
UV_OFFLINE=1 ./piloto preparar --instalar
uv --offline --no-cache pip check --python .venv/bin/python
./piloto probar
```

Si falta un paquete en la caché, registra el diagnóstico en T006.
El tablero y las pruebas de la biblioteca estándar siguen disponibles.
La prueba del registro de aplicaciones se omite si falta Django.

Los seis paquetes de `servidor/` se importan como `servidor.investigacion`,
`servidor.agentes`, `servidor.conocimiento`, `servidor.integridad`,
`servidor.telemetria` y `servidor.administracion`. El kit mantiene
`kit.nucleo` y `kit.adaptadores` separados del entorno del servidor.


### Sesión privada para solicitudes del portal

Esta ruta es distinta del ensayo simulado. Requiere una instalación
actualizada y una sesión privada del titular en el mismo entorno que
el portal. No habilita por sí sola el transporte de producción. Si
faltan referencias verificadas de tarifa o saldo, no hay arranque real.

1. En el panel de administración, pulsa **Fundadores** en el proyecto.
   Elige modelo y tokens previstos para Atlas y Nara. El pensamiento es
   opcional. Puedes dejar sin modelo a Vega, Lira e Iris o quitarles la
   selección y guardar de nuevo. El plan es común a tus proyectos.

   El selector usa el [catálogo público de chat de NaN](https://nan.builders/docs/models),
   no una consulta a tu cuenta. La selección no acredita
   cobertura de la suscripción. Guardar un modelo
   no verifica su disponibilidad ni permite enviarle una solicitud.
   Cada agente tiene su propia asignación por sesión. Compartir modelo
   no comparte ni suma los presupuestos. El disponible descuenta lo ya
   consumido y reservado por ese agente en la sesión, no el historial
   de otras sesiones. No hay que guardar límites por modelo.

   El ejecutor reconoce los 20 identificadores de chat. Para enviar una
   petición debe comprobar las capacidades del modelo exacto, incluido
   el límite total de respuesta y razonamiento. Sin evidencia de tarifa
   y cobertura no se interpreta «incluido» como una tarifa verificada
   ni se sustituye el modelo por otro.

   Para los 18 modelos adicionales, la integración privada recibe
   `sesion_web.main(referencias=...)` con una referencia independiente
   por identificador: `(versión, (entrada, caché, salida))`. La versión
   comienza por `nan-privada:` y lleva un identificador no vacío. Los
   tres importes internos se expresan en centésimas por millón de tokens.
   El operador debe contrastarlos con el panel. No hay tarifas nuevas
   incorporadas ni se aceptan tres ceros como prueba de cobertura. El
   comando normal no aporta esas referencias. La protección contra
   cargos adicionales sigue bloqueando la producción.
   El portal muestra las previsiones, los límites, las reservas y el
   consumo de IA en tokens. La previsión conjunta suma un turno de cada
   fundador de la pareja. El formulario de inicio propone la menor de
   las dos previsiones y permite editarla antes de confirmar.
2. Una vez por sesión, desde la raíz y con el entorno virtual activo:

   ```sh
   python -m servidor.agentes.sesion_web --directorio RUTA_PRIVADA
   ```

   Usa el directorio original fuera del repositorio. Identifícate y
   confirma el periodo, las tarifas y las identidades. No escribas la
   clave del proveedor en los formularios ni en la línea de órdenes.
3. En **Sesión privada**, pulsa **Solicitar conexión** y lee el estado de
   la solicitud. Pedir la conexión no confirma presencia ni concede permiso.
   El ejecutor solo atiende
   solicitudes posteriores al inicio de la sesión y con menos de cinco
   minutos de antigüedad. Una petición para otro proyecto desconecta
   la pareja del anterior; no revoca su permiso. Revócalo por separado
   si no quieres que se reanude. Ctrl+C cierra la sesión privada.
4. En **Gestionar el modo real**, pulsa **Preparar lanzamiento** para
   comprobar la presencia y los topes. Revisa el resultado o el motivo
   de bloqueo. Este paso no concede permiso ni consume tokens ni envía
   solicitudes al proveedor.
5. Revisa el alcance, el total de tokens por turno.
   **Iniciar investigación** concede permiso de
   gasto dentro de esos límites. Comprueba el trabajo registrado en
   **Actividad del proyecto**. Un permiso no acredita un envío.
   Por ejemplo, si escribes 1.100, se reservan 1.100 tokens por turno,
   incluido el margen interno. Si intervienen ambos, serían
   2.200 tokens entre los dos. No es consumo medido ni el presupuesto
   total. La reserva no garantiza disponibilidad del proveedor.

### Lanzamiento web con ejecutor privado de NaN

El titular no necesita una terminal. El operador debe preparar el
servicio privado y habilitar el proyecto antes de solicitar la conexión.

1. En **Fundadores**, guarda los modelos y revisa los límites. Esta
   vía admite la pareja `deepseek-v4-flash` y `qwen4-max` con las dos
   tarifas acreditadas. No sustituye una selección incompatible.
2. En **Sesión privada · NaN**, indica los tokens diarios de Atlas y
   Nara. Confirma la consulta de cuenta y catálogo y la creación de
   las identidades que falten. Pulsa **Solicitar conexión**. Actualiza
   la página para ver el estado. No se permite duplicar la solicitud.
3. Cuando aparezca **Sesión conectada**, pulsa **Preparar lanzamiento**.
   Confirma la conexión de la pareja con los mismos límites. Revisa P1,
   los tokens totales por turno. Las subpreguntas son opcionales.
4. Solo **Iniciar investigación** autoriza gasto. Pueden producirse
   más de dos envíos. El permiso no sustituye las validaciones del
   proveedor ni garantiza que la investigación termine en una sesión.

**Cambio de proyecto en Fundadores.** En la instalación privada por titular,
abre el proyecto que quieres usar y pulsa **Arrancar ejecutor**. Ese botón
no consulta al proveedor ni concede permisos. Para cambiar de proyecto,
finaliza la sesión anterior si está activa o pausada y detén su ejecutor.
Abre Fundadores en el siguiente proyecto y repite el arranque. No hay que
reiniciar el servidor. Una sesión finalizada no se puede reanudar.

Tras `recovery_failed`, si el ejecutor está apagado, su marca coincide
con la solicitud y no quedan intentos pendientes de conciliación, el
titular puede elegir **Reanudar ejecutor con los tokens restantes** en
Fundadores. Se comprueban de nuevo el permiso y los límites; no se
abre otra sesión ni se autoriza un reintento de crítica.
`recovery_denied` no admite este rearme.

El supervisor privado admite `LA_HORDA_NAN_OWNER=admin-<id>` en lugar de
`LA_HORDA_NAN_PROJECT`, con `LA_HORDA_NAN_TOKEN_TEST=1` y un directorio
privado `LA_HORDA_NAN_DIRECTORIO` exclusivo del titular y de esta base.
El selector local recuerda un proyecto para recuperar su sesión, nunca
un permiso. El modo fijo tiene prioridad. El arranque genérico no hereda
esta configuración.

**Operación local con proyecto fijo.** En el proceso web de ensayo, `LA_HORDA_NAN_PROJECT`
identifica el proyecto que verá el formulario. El operador inicia antes
un proceso privado separado, `python -m servidor.agentes.sesion_portal_nan`,
con `--proyecto` (mismo identificador), `--titular` (usuario administrador),
`--directorio` (perfiles privados) y `--tarifas` (archivo local privado).
No introduzcas claves en el portal, los argumentos ni ese archivo.

El archivo JSON debe ser del operador, modo `0600`, de menos de una hora.
Tras reclamar `CONSULTAR`, el trabajador lee de `/v1/usage` el periodo UTC
vigente y el saldo disponible. No los introduzcas manualmente. Si incluyes
`period_start` y `period_end`, ambos deben coincidir en segundos Unix.
El límite interno `included_micros` es opcional: por defecto 140 000 000;
solo se puede reducir. Un saldo insuficiente impide conectar.
El archivo exige `included_only` verdadero (confirma que has excluido las
recargas automáticas), `versions` y `panel`. Estos dos últimos objetos usan los identificadores
de los dos modelos: versión de tarifa y lista de tres cadenas decimales
por millón de tokens (entrada nueva, caché y salida), respectivamente.
Contrasta los importes con el panel vigente antes de iniciar el servicio.

Solo se atiende una solicitud posterior al arranque. Hay cinco minutos
para establecer la conexión. Una vez conectada, no hay corte horario.
Si la conexión falla, comprueba el periodo, las tarifas,
la disponibilidad de los modelos y el acceso del titular antes de volver
a iniciar el proceso. No se reanuda automáticamente un permiso anterior.

### Límite de producción de NaN

Con `--nan`, la sesión privada requiere una terminal interactiva.
`CONSULTAR` permite consultar la cuenta y el catálogo durante esa sesión;
no autoriza inferencias. Solicitar conexión o preparar el lanzamiento
tampoco concede permiso de gasto.

Al pulsar **Iniciar investigación**, el titular asume los posibles
cargos adicionales y el uso de paquetes solo para ese lanzamiento,
incluidas las subpreguntas si las autorizó. Los límites de tokens no
son un tope monetario. El informe `/v1/usage` redondea y puede tardar
un minuto en reflejar consumos. El proveedor no garantiza que solo se
use lo incluido.

El ejecutor comprueba la aprobación antes de consultar por turno,
reservar y enviar. Un permiso anterior sin aprobación explícita no sirve
para enviar a NaN. Si la página de confirmación es antigua, vuelve a
preparar el lanzamiento. Revocar o dejar vencer el permiso impide nuevos
envíos, pero no anula consumos ni libera reservas pendientes.

El contraste local compara la tarjeta de precios con la referencia
`nan-2026-11-v1`. Una confirmación sustituye la anterior y dura como máximo una hora. La sesión comprueba el operador,
periodo, saldo, margen por redondeo y techo económico interno.
La aprobación no sustituye estas comprobaciones ni los límites de tokens
por identidad y modelo.

El lector privado del catálogo distingue fallos de credencial, HTTPS,
rechazo HTTP, catálogo inválido, campo ausente y límite de tokens no
compatible. `ErrorCapacidades.motivo` indica la etapa sin incluir la
respuesta. No se reintenta ni se supone que el límite cubra también
el razonamiento si el modelo no lo confirma.

### Prueba real con límites de tokens

Para el proyecto seleccionado o el fijado con `LA_HORDA_NAN_PROJECT`, el operador
puede configurar `LA_HORDA_NAN_TOKEN_TEST=1` en el portal y el proceso
privado. En este último usa `--prueba-tokens` en lugar de `--tarifas`.
Guarda un plan con Atlas y Nara y, si lo deseas, Vega, Lira e Iris.
No se sustituyen modelos automáticamente. En Fundadores, revisa las
asignaciones por agente y pulsa **Comprobar conexiones**. La consulta
no autoriza gasto. Si hay un error de configuración, corrige el plan y
vuelve a comprobarlo. El ejecutor espera otra solicitud explícita, sin
repetir consultas ni inferencias por su cuenta.
Tras conectar y preparar el lanzamiento, revisa los tokens por turno
y las subpreguntas. En el portal por titular, al confirmar una sesión
nueva puedes elegir entre dos modos:

- **Automático** (predeterminado): estima la entrada por los bytes del
  JSON, sin recortar propuestas. Prevé 4.096 tokens de salida y otros
  4.096 si se pide razonamiento explícito. Añade el 10 % de la previsión
  como margen, redondeado hacia arriba. No es el consumo medido.
- **Manual**: reserva el total indicado para cada turno. El total incluye
  el margen automático del 10 %
(redondeado hacia abajo, mínimo un token). No necesitas indicar minutos. Marca la autorización y pulsa **Iniciar investigación**
solo si aceptas los posibles cargos. La prueba hace llamadas reales.
Los límites de tokens no garantizan un coste máximo. Las referencias
internas son estimaciones de la [guía](https://nan.builders/model-guide)
y la [API](https://nan.builders/docs/api), no tarifas verificadas.
La Horda no compra recargas; no conoce la configuración automática externa.
Se comprueban el periodo, saldo, capacidades, reservas y permiso vigente.

Una sesión anterior conserva su previsión hasta que confirmes un cambio
en **Avance de investigación**. Si la entrada no deja espacio para responder,
selecciona el modo automático o aumenta el total manual. El cambio solo afecta
a turnos futuros: no amplía las asignaciones ni repite envíos. Si quedan
intentos pendientes, espera a que se concilien antes de cambiar el modo.

**Reintentar crítica (Fundadores).** Si un intento se concilió sin una
crítica válida, la sesión activa muestra el autor y los tokens que siguen
cargados. El titular puede marcar la confirmación y pulsar **Autorizar
reintento** para permitir una sola intervención adicional con el presupuesto
existente. No inicia otra sesión. Si el formulario ha caducado, actualiza
la página y comprueba si la opción sigue disponible.

**Retry critique (Founders).** When an attempt has been reconciled without
a valid critique, the active session shows the author and tokens still
charged. The owner can tick the confirmation and select **Authorize retry**
to allow one extra intervention from the existing budget. This does not
launch a new session. If the form is stale, refresh the page and check
whether the option is still available.

La solicitud de conexión debe atenderse en cinco minutos. La sesión conectada
no caduca al cumplir una hora. Termina como máximo al acabar el periodo
observado de la cuenta. Siguen vigentes los límites de tokens, el saldo,
la presencia, la revocación y las comprobaciones por turno. Una sesión
detenida no se reactiva: se necesita una nueva solicitud.

Si esta instancia conserva únicamente la conexión ficticia caducada de
la jornada 21, la prueba puede iniciar perfiles reales al autorizar su
creación. La transición conserva el registro del ensayo y sus límites.
No convierte identidades ficticias en reales ni permite reemplazar perfiles
reales perdidos. Para estos últimos se necesita el directorio original.

Si el proyecto nació con agentes simulados, la casilla **Autorizo llamadas
reales a NaN** solo vale para el lanzamiento y la sesión que estás revisando.
No cambia la plantilla ni reactiva permisos anteriores. Si hay un permiso
sin usar, revócalo antes de solicitar una nueva conexión. Tras iniciar,
Fundadores distingue entre permiso sin intentos, intentos pendientes,
resultado incierto y respuesta registrada. No repitas el lanzamiento para
comprobar el progreso: actualiza la página o abre **Actividad del proyecto**.

### Continuar P1 tras un consumo sin propuesta

Si **Actividad del proyecto** registra consumo de Atlas pero ningún original,
no repitas el envío con el permiso anterior. Para continuar desde el mismo
proyecto, revoca ese permiso y solicita una nueva conexión desde Fundadores.
En **Preparar lanzamiento**, comprueba el alcance y los tokens por turno.
La casilla de nueva tarea autoriza otro consumo: no recupera la respuesta
anterior ni descuenta los tokens ya contabilizados. Solo **Iniciar
investigación** concede el permiso. Una solicitud de conexión no lo concede.

Sin reintentos automáticos solo se permite pasar de la primera tarea a la
segunda. Para continuar tras dos intentos fallidos de P1, revoca el permiso
anterior **antes** de solicitar otra conexión. En Fundadores:

1. Pulsa **Arrancar ejecutor**. Actualiza hasta ver **Esperando conexión**.
2. Pulsa **Comprobar conexiones**. Espera a que la sesión esté conectada.
3. Pulsa **Preparar lanzamiento** y revisa modelos, límites y alcance.
4. Confirma la nueva tarea y marca **Autorizo reintentos automáticos** si
   aceptas el consumo adicional. Solo entonces pulsa **Iniciar investigación**.
5. En **Intentos recientes**, comprueba tokens medidos, motivos y aportes
   registrados. Un intento completado no equivale a un aporte aceptado.

Los reintentos se limitan a las propuestas de P1 en la prueba por tokens
con autorización explícita. Si un fundador falla, el otro puede proponer.
Cada tarea nueva exige consumo anterior medido y conciliado; no se repite
un envío pendiente o incierto ni la propuesta ya registrada de un autor.
La revisión automática se aplaza durante el envío normal. **Detener ejecutor**
no revoca el permiso ni cancela retroactivamente una petición ya enviada.

El operador puede habilitar el arranque web en Linux con `pidfd_open`:
`LA_HORDA_NAN_DIRECTORIO` apunta al directorio original de perfiles del
proyecto autorizado, absoluto, privado (0700) y fuera de la aplicación.
En esta modalidad las solicitudes se atienden desde el proceso del portal,
no desde la CLI. Si termina el proceso web, el ejecutor también se detiene.

`LA_HORDA_DIAGNOSTICOS` habilita un directorio privado separado (0700)
para respuestas rechazadas y contexto (0600). No lo publiques ni lo incluyas
en el kit. Los registros dejan de consultarse a las 24 horas y se eliminan
al registrar evidencia o durante el mantenimiento del ejecutor. Con el
proceso apagado la eliminación física queda pendiente. Solo se muestran
motivos predefinidos. La revisión vuelve a interpretar localmente la
respuesta sin consultar al proveedor ni convertirla en propuesta. Sin este
directorio no hay reproducción ni correcciones basadas en rechazos anteriores.

### Colaboración abierta desde la primera propuesta

Al confirmar un nuevo lanzamiento real en la prueba por tokens de un proyecto
creado con agentes simulados, marca **Mostrar cada propuesta** para compartir
el texto completo y las subpreguntas con quienes pueden consultar el proyecto.
Sin esa selección se conserva la reserva de los originales. No se pueden abrir
propuestas anteriores reenviando un formulario.

La primera propuesta válida que se registre permite iniciar el debate sin
esperar al segundo fundador. El consumo de tokens no demuestra que se haya
registrado una propuesta. Las subpreguntas son sugerencias de trabajo, no una
división definitiva ni una autorización para gastar tokens en nuevas ramas.
Quien aporta después de leer la propuesta participa en un debate abierto, no
en una revisión a ciegas. Se mantienen los requisitos de validación externa.
