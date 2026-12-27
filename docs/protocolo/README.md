# Protocolo de participación

La tarea [T019](../tareas/T019.md) coordina el contrato común del kit, REST y MCP.

## Acceso · Paso 06

1. Identifica la operación y las versiones en el [glosario](glosario.md).
2. Compara las entradas y salidas de [acceso](acceso.json) con las
   [reglas de lectura](acceso.md).
3. Consulta las [decisiones pendientes](pendientes.md) antes de reutilizar
   un campo como requisito.

Los ejemplos son ficticios. Los nombres ingleses son convenciones de
trabajo de T019 según [PLAN.txt](../../PLAN.txt) §29.3. El texto en
español e inglés explica el mismo caso. Ningún ejemplo acredita una
instalación, una autorización real ni una prueba de REST o MCP.

Desde la raíz, ejecuta `python3 -B docs/protocolo/test_acceso.py` para
comprobar los ejemplos. La prueba busca campos y referencias concretos.
La revisión de lo que revelan los textos sigue siendo manual.

## Reservas, presencia y recuperación · Paso 07

Consulta los [recorridos](reservas.md) y sus [datos ficticios](reservas.json).
Desde la raíz, `python3 -B -m unittest discover -s docs/protocolo -v`
ejecuta acceso y [reservas](test_reservas.py) con la biblioteca estándar.
El reloj y los estados existen solo dentro del ensayo documental.

## Entregas y comprobantes · Paso 08

Sigue [R18 sobre V3](entregas.md) con los [ejemplos](entregas.json)
y las [pruebas de contrato](test_entregas.py). El comando de descubrimiento
anterior incluye también O09 y O10. Para aislar este paso ejecuta
`python3 -B docs/protocolo/test_entregas.py`.

## Manual y catálogo · Paso 09

Empieza por el [manual de La Horda](manual.md) y abre el
[catálogo de ejemplo](catalogo.json). Para localizar una petición y
su respuesta, abre el archivo local indicado en `file` y busca `example`
en `cases`. En acceso se busca por `id`. En reservas y entregas se usa
la clave del objeto. Cada referencia ilustra una variante de la operación.

Desde la raíz, `python3 -B docs/protocolo/test_catalogo.py` comprueba
tablas, referencias, versiones, principios y el intercambio de lectura.
La [prueba](test_catalogo.py) modifica copias en memoria para detectar
omisiones comunes, cambios de capacidades y diferencias de transporte.
El texto libre requiere revisión editorial. No se conectan clientes ni
se verifica la firma de paquetes. El descubrimiento incluye los cuatro
archivos de pruebas.

## Auditoría de las doce operaciones · Paso 10

Para cada fila del manual, busca en el mismo archivo del catálogo
`example` para la respuesta y `error_example` para el rechazo.
Los ejemplos son alternativas. Para reproducir los cuatro rechazos
nuevos de reservas, sigue esta secuencia con el reloj del ensayo.

```text
O05-first --> O08-partial --> O08-other (250) --> O11-stale (350)
  --> O12-active (350) --> O11-release --> O12-close --> O07-closed (430)
```

Los cuatro rechazos conservan el estado que había al llegar al instante
indicado. Véanse `test_rejections_preserve_state` y la matriz de la
[ficha T019](../tareas/T019.md). Los campos mínimos de `test_catalogo.py`
corresponden a las variantes elegidas. El esquema definitivo sigue abierto.

## Servidor local de operaciones · T023

El ensayo comparte una operación y un estado en memoria entre dos
adaptadores. El cliente de pruebas de Django resuelve la ruta
`POST /api/v1/{op}`. Las herramientas `lahorda_{op}` usan
[MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)
por entrada y salida estándar. Cada petición incluye las tres versiones
y el objeto `input`. Los datos de identidad, permisos, reloj y condiciones
previas se fijan en el anfitrión y se excluyen del mensaje del cliente.

El adaptador HTTP del ensayo devuelve 200 si se pudo procesar la
operación y distingue `result` de `error` en el cuerpo. El adaptador MCP
entrega el mismo objeto en `structuredContent` y en un bloque de texto.
Un rechazo de la operación marca `isError`. Los fallos de sintaxis,
método o transporte son errores separados. Los nombres y códigos del
ensayo conservan las [decisiones abiertas](pendientes.md).

Desde la raíz se pueden comparar las operaciones y sus efectos

```bash
.venv/bin/python -B -W error -m unittest pruebas.test_transportes pruebas.test_servicio
.venv/bin/python -B -m pruebas.contract_case
```

Los 42 ejemplos incluyen los 24 casos principales del catálogo. El
lector prepara cada escenario sin transmitir su identificador. Se
comparan también los efectos de 104 cambios de versión o autoridad.
Los escenarios de reserva usan segundos desde el inicio. El ejemplo
histórico de una entrega usa horas del día y conserva el comprobante
incluso tras cambiar la tarea. No admite nuevas reservas.

Para el cliente MCP de solo lectura, usa el comando
`.venv/bin/python -B -m servidor.agentes.ensayo`. Negocia la sesión MCP,
consulta `tools/list` e invoca `lahorda_explore` con el argumento

```json
{"protocol_version":"1.0.0","catalog_version":"cat-1","kit_version":"0.4.0","input":{"scope":"public"}}
```

El proceso se inicia sin identidad de agente, permisos de escritura
ni credenciales. La ruta HTTP se monta únicamente en el ensayo aislado.
Los identificadores y enlaces de ejemplo son ficticios. Los datos se
pierden al cerrar este anfitrión. La identidad acreditada, los saldos,
las reservas persistentes y la conexión desde un entorno externo
requieren sus propias comprobaciones.
