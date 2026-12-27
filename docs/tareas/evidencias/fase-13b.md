# La Horda · Del inicio de P1 a la primera oferta

El 21 de diciembre de 2026 se integraron las correcciones de idioma
de J35, la conciliación entre proyectos de J36 y el ejecutor del
[ensayo local](../../../README.md#desde-el-botón-de-p1-hasta-las-ofertas-de-trabajo).
La [fase anterior](fase-13a.md) ya verificaba las operaciones por
separado. En esta versión la persona conecta los perfiles y envía
un solo formulario de inicio. El ejecutor consulta el historial para
elegir los pasos posteriores.

## Recorrido observado

El [guion de Firefox](fase-13b-firefox.py) ejecutado desde la copia
principal confirmó lo siguiente en Firefox 157.0, tras tres sondeos
del portal. Los números corresponden al historial de una pregunta
ficticia sobre salas.

```text
Inicio en P1 (#4)
    |
    +-- Primera propuesta (#12)
    |       |
    |   Desconexión y reanudación con las mismas identidades
    |       |
    +-- Segunda propuesta y apertura conjunta
    |
    +-- Crítica (#24) y división de P1
    |       |
    |       +-- P2   Dos propuestas, crítica y decisión atómica
    |       +-- P3   Dos propuestas, crítica y decisión atómica
    |
    +-- Dos ofertas visibles (#72)
            |
            +-- Atlas guarda y cede una hoja
            +-- Luz retoma sin cuenta y obtiene un comprobante
```

Se comprobaron seis originales de dos fundadores, tres aperturas,
tres críticas, una división y dos hojas en un proyecto. En la
ejecución final el relevo correspondió a P2. La hoja elegida puede
variar entre proyectos. El mismo comprobante apareció una vez en
cada seguimiento. El informe externo de 73 tokens ficticios se
contó una sola vez. Los textos proceden de reglas locales y los
fundadores simularon las propuestas con cero tokens de inferencia.
No se resolvió ni se validó científicamente la pregunta.

La prueba usa el formulario y el JavaScript de Firefox. Django
Client procesa las solicitudes en memoria, incluido el control CSRF,
con una base SQLite privada. La repetición sobre la versión corregida
reprodujo los cuatro hitos y el relevo de P2. Para repetirla desde
la raíz se necesita el Firefox de Playwright que usa el adaptador
de J30.

```bash
.venv/bin/python -I -B docs/tareas/evidencias/fase-13b-firefox.py
```

También se probó `./piloto fundadores` como proceso separado en una
copia desechable con SQLite. Los dos perfiles esperaron al inicio en
Firefox. Se observaron seis propuestas conciliadas, tres críticas,
dos ofertas y un relevo externo. La señal de interrupción desconectó
los perfiles y el proceso terminó con código cero. La comprobación
de PostgreSQL se hizo por separado.

## Revisión y controles

Se aceptaron las entregas recuperadas de J35 y J36 tras cotejar sus
referencias con los archivos de partida y ampliar su cobertura. La
primera solo verificaba cabeceras en parte del recorrido y la segunda
necesitaba dos proyectos para comprobar que se separaban los consumos.
Las correcciones se reprodujeron en copias privadas de la integración.

- J35 conserva la rama seleccionada y el periodo al cambiar de idioma.
  Se verifican la vuelta desde una incidencia, el texto de la próxima
  acción, las denegaciones y la ausencia de datos administrativos en
  las vistas públicas. Se trasladaron tres funciones de comprobación a
  `pruebas/idioma_selector.py` para respetar los límites del inventario.
- J36 usa dos proyectos con la misma pregunta y tres procesos.
  Contrasta cada acuse con el proyecto, el titular, la sesión, la plaza,
  el consumo contabilizado, la reserva y el saldo común.
- La revisión independiente J37 detectó una posible interrupción entre
  reservar y reclamar el turno. Esas escrituras ahora se confirman
  juntas antes de generar el texto. El depósito, la conciliación y la
  liberación se confirman juntos al conocer el resultado. Se comprobó
  el bloqueo durante una pausa, una solicitud de ayuda y un vencimiento.
  Un resultado incierto conserva su reserva y requiere conciliación.
- La conexión del ensayo queda asociada al proyecto. El titular de la
  raíz autoriza P1. Se comprobó el rechazo de otro administrador, la
  desconexión con Ctrl+C, la renovación sin elevar límites individuales,
  la espera cuando hacen falta tres autores y la detención después de
  dividir P1 cuando el permiso no incluye las subpreguntas.
- J37 emitió un dictamen favorable para el piloto simulado. La huella
  combinada de los 19 archivos revisados es
  `341bbddf3958403795d1f1fe1d15ae39b5e44db4484fc35e1498408725f5bf8e`.
  El dictamen se limita a la revisión del código local.

## Verificación de la versión integrada

**Pasaron 108 pruebas locales distintas** de la versión integrada.
El [listado de casos](fase-13b-pruebas.tsv) identifica cada serie.
Sus duraciones se solapan.

| Serie | Casos superados | Tiempo de la serie |
| --- | ---: | ---: |
| Supervisión, actividad, configuración y revisión bilingüe | 67 | 61,713 s |
| Autonomía, kit, motor, permisos e intentos | 28 | 200,083 s |
| Acceso, límites, fondo, seguimiento e idioma | 5 | 95,762 s |
| Compilación del catálogo inglés | 1 | 0,056 s |
| Activación, pausa, recorrido y entrega | 4 | 139,171 s |
| Piloto local con reinicios | 1 | 261,804 s |
| Observatorio, ejecución separada | 1 | 37,238 s |
| Reserva local, ejecución separada | 1 | 37,527 s |

Las pruebas del observatorio y de la reserva local alcanzaron el límite
de 40 segundos mientras coincidían varias series. Las dos pasaron al
repetirlas por separado con los límites originales. Las duraciones
de las series del portal y del flujo de activación incluyen esos
primeros intentos. El piloto local completó sus reinicios dentro del
margen de 270 segundos para el subproceso de planificación.

Para comprobar las huellas del código integrado, el guion del navegador
y los resultados, ejecutar desde la raíz
`sha256sum --check --quiet docs/tareas/evidencias/fase-13b.sha256`.

Las copias de ensayo coincidieron con los 703 archivos de entrada de
Z01. Las 52 fichas del tablero pasaron la validación. Las jornadas
anteriores conservan sus registros y resultados originales.

| Comprobación | Versión o resultado |
| --- | --- |
| J33 | `dcc160c1108d` |
| J34 | `ee7bda6c8a8a` |
| J35 | `0598509149f7` |
| J36 | `d6de152f8b4b` |
| Primera ejecución de Z01 | `8102378d0a962594bca0c95c66eb12426379de60f49e23fd5d7da4739defe1fd` |
| Z01 tras corregir las pruebas | `980a63ee8823ba2c53536d29c85cdb5a7729ce1f342407f34ea6f7efe1d42b36` |

### Primera ejecución completa y recuperación de comprobantes

La [primera ejecución](fase-13b-z01-8102378d0a96.json) en la terminal
del equipo duró 32 min 55 s. De 1.090 casos, 1.082 pasaron, dos
fallaron y seis tuvieron la omisión documental prevista. Pasaron los
13 que fallaban en la jornada 12, el ciclo de PostgreSQL, la
planificación en PostgreSQL y el recorrido HTTP local.

Se reprodujeron los dos fallos de `ReceiptPauseTests`. El supervisor
omitía la identificación de la base privada. Además, el recorrido
compartido ya completaba la entrega que se quería interrumpir.
Solo cambiaron `pruebas/test_motor.py` y `pruebas/test_kit_limites.py`.
El primero cede el control cuando P4 está disponible. Cada escenario
usa la instalación original de Atlas y ejecuta su propio relevo.
El segundo identifica la base en ambos procesos y la comprueba antes
de crear el esquema o reconectar. En las tres fases, tanto la falta
de reserva como una ruta ajena se rechazaron sin escribir archivos.

La revisión independiente confirmó que se conservan las aserciones.
Tras una pausa, el kit utiliza el comprobante local sin consultar O10.
Si se pierde la respuesta, lo recupera con una consulta O10. Repetir
la recuperación no permite trabajar, duplicar la entrega ni volver a
contabilizar los 73 tokens ficticios de Sol.

En la versión corregida pasaron **60 pruebas** en 79,172 s, sin
omisiones. Para repetir la selección desde la raíz se usa

```sh
.venv/bin/python -B -m unittest -v \
  pruebas.test_kit_limites pruebas.test_motor pruebas.relevo_hoja_case \
  pruebas.test_kit_cliente.ModelAdapterTests \
  pruebas.test_ronda.RoundTests.test_inventory_does_not_read_reports \
  pruebas.test_ronda.RoundTests.test_qwen_reviews_all_cases_once_and_resumes_beyond_52 \
  pruebas.test_autonomia
```

Firefox 157.0 repitió el [recorrido de P1 a P4](fase-13a-firefox.py)
con inicio en #4, actividad en #9, crítica en #24 y oferta en #84.
El inventario conserva los 1.090 casos en el mismo orden. La selección
anterior incluye 12 controles de `relevo_hoja_case` que se invocan
directamente y quedan fuera del descubrimiento automático.

### Cierre de Z01

La [segunda ejecución completa](fase-13b-z01-980a63ee8823.json) de
`./verificar-fase` terminó el 21 de diciembre de 2026 a las 22:09
de Bogotá. Duró 34 min 7 s. **Z01 superada** con 1.084 casos
aprobados, cero fallos y las seis omisiones documentales previstas.
El tablero validó sus 52 fichas.

Se cotejaron los 703 archivos de la versión `980a63ee8823` y el
inventario ordenado de 1.090 casos. Pasaron los 13 casos que
fallaban en la jornada 12 y los dos de recuperación de comprobantes.
La serie incluyó PostgreSQL, HTTP local, el motor, el kit, la
autonomía del ensayo y los límites por modelo. Los seis casos
documentales omitidos siguen sin aportar evidencia de ejecución.

## Primera investigación con modelos reales

El límite acordado se aplica por proyecto y modelo en la previsión y
en la reserva. DeepSeek Flash y Qwen 4 Max tienen un máximo acumulado
de 100.000.000 de tokens cada uno. Las reservas incluyen el margen y se
sustituyen por la medición al conciliar. El cambio de día conserva ese
acumulado. Siguen vigentes el límite común de 140 créditos por periodo,
el saldo incluido disponible, los límites individuales y cero recargas.

El piloto simulado conserva su plantilla. La solicitud de estos dos
modelos para J38 no reasigna identidades ni modifica proyectos previos.
No se enviaron datos a proveedores de inferencia. Para el uso real falta
vincular los modelos a los perfiles del proyecto, comprobar tarifa,
saldo y exclusión de recargas, y habilitar un adaptador de inferencia
medible con permiso propio. El botón de P1 solo autoriza el ensayo
local. Z01 ya satisface el requisito de regresión de J38.

El ejecutor actual genera dos propuestas mediante plantillas y exige
que coincidan con ellas antes de continuar. También fija la crítica
y la decisión. Para comprobar J38 se necesitan dos propuestas
independientes, una crítica posterior a su apertura y una decisión
justificada a partir del debate. Se deben identificar el autor, el
modelo y el consumo de cada turno, y comprobar la oferta atómica y
el relevo sin cuenta en la misma investigación.
