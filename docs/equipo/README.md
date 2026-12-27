# Una jornada de La Horda en Herdr

Usa terminales de shell en la misma carpeta de trabajo. El lanzador
prepara las instrucciones para cada programa. No hace falta pegar el
plan ni mantener abierto el chat original de Codex.

## Octava jornada · siete terminales y dos ampliaciones

Consulta la [guía de la octava jornada](octava.md). El reparto se
inspecciona con `./equipo octava --ver`. Comprueba las protecciones
con `./equipo octava --comprobar`. La opción `./equipo octava --nan`
solo comprueba los programas locales. Pi y OpenCode usan sus sesiones.
El primer comando de trabajo es `./equipo octava astra-1`.
Qwen 4 Max programa en copias aisladas con `./equipo octava qwen4-max`.
Qwen 4 35B y DeepSeek revisan en lectura.

## Séptima jornada · cinco terminales durante 15 horas · histórica

Consulta la [guía de la séptima jornada](septima.md). Puedes ver
el reparto con `./equipo septima --ver`. Astra y Opus programan en
paralelo. Neon, DeepSeek y Qwen revisan las versiones publicadas.
Usa `./equipo septima --estado` para seguir a los cinco y
`./equipo septima --verificar` para comprobar los registros.

## Cuarta jornada · prueba de 90 minutos · histórica

[Guía de trabajo paralelo](cuarta.md). Usa `./equipo cuarta --ver`
para ver las cuatro órdenes y comprobar el socket local sin iniciar
el reloj. Astra integra y Opus desarrolla en una copia aislada.

## Tercera jornada · cuatro terminales durante 15 horas · histórica

Consulta la [guía de la tercera jornada](tercera.md) y el reparto con
`./equipo tercera --ver`. Una orden por ventana en la raíz del proyecto.

```bash
./equipo tercera astra
./equipo tercera claude
./equipo tercera deepseek
./equipo tercera qwen
```

El supervisor recupera las llamadas interrumpidas. Repite la misma
orden para seguir una cola desde otra ventana. Usa `./equipo estado`
para ver los cuatro agentes y `./equipo detener` para pararlos.
Las secciones siguientes documentan las jornadas anteriores.

## Segunda jornada · reparto automático histórico

La primera jornada ya venció. Para ver el reparto y comprobar qué
clientes están instalados, ejecuta `./equipo ronda --ver --qwen`.
La vista previa lee los archivos locales sin invocar modelos ni consultar
saldos. Mantén disponibles las sesiones de Codex, Claude Code, Pi con
NaN, Antigravity y, para el quinto cliente, OpenCode con NaN.

### Una ventana por agente en Herdr

Abre cinco terminales de shell en la raíz de La Horda. Ejecuta solo
la orden de cada fila en su ventana. Si empiezas por los revisores,
podrán preparar los primeros informes mientras abres Codex.

| Ventana | Orden |
| --- | --- |
| Claude Code | `./equipo ronda claude` |
| DeepSeek con Pi | `./equipo ronda deepseek` |
| Gemini con Antigravity | `./equipo ronda gemini` |
| Qwen con OpenCode | `./equipo ronda qwen` |
| Codex | `./equipo ronda codex` |

La primera orden inicia el plazo común de diez horas. Cada orden
arranca solo el cliente elegido y puede consumir cuota. El orden es
libre. Mantén las ventanas abiertas, el equipo despierto y la conexión
disponible. Solo Codex modifica el proyecto.

Cada ventana muestra el encargo, el tiempo transcurrido cada 30 segundos
durante las llamadas largas y el número de entregas. «Esperando cambios
de Codex» indica que el revisor ya terminó los casos disponibles y sigue
pendiente de nuevas versiones. Al terminar Codex, los revisores completan
los casos restantes dentro del plazo. La última salida genera el balance.

El inicio conjunto sigue disponible con `./equipo ronda --qwen` para los
cinco clientes o `./equipo ronda` para los cuatro primeros del cuadro
de límites. La jornada conserva la modalidad elegida al empezar. El
lanzador rechaza mezclar las dos modalidades o duplicar un cliente.

### Límites y funciones

| Cliente | Máximo de intentos | Función |
| --- | ---: | --- |
| Codex | 30 | 15 bloques de desarrollo y contraste, un escritor |
| Claude Code | 3.112 | Revisar implementación y detectar fallos concretos |
| DeepSeek V4 Flash con Pi | 1.746 | Buscar contraejemplos, concurrencia y recuperación |
| Gemini con Antigravity | 133 | Revisar el uso y la privacidad, al menos 115 s entre inicios |
| Qwen con OpenCode | Sin tope | Contrastar estados, permisos y cifras con las pruebas, al menos 60 s entre inicios |

Cada cola tramita un encargo a la vez. Los máximos parten de 778 y 582
entregas anteriores para Claude y DeepSeek, de los 15 pasos previstos
para Codex y de las 133 respuestas de Gemini. Para Gemini se redondeó
la mediana de 114,37 segundos entre entregas anteriores. Qwen revisa
los 82 casos iniciales y las versiones nuevas que publique Codex
dentro del plazo. El estado muestra las respuestas con
tokens comunicados cuando el adaptador dispone de ese dato.

Un intento es un arranque reservado, incluso si el cliente falla.
El límite por tarea no controla sus peticiones internas ni equivale a un
saldo de créditos. Los clientes siguen sujetos a sus cuotas. DeepSeek
puede gastar créditos y los paquetes o recargas que tengas configurados
en NaN. El presupuesto de los fundadores científicos sigue por definir.

La opción de OpenCode comprueba el proveedor `nan` en
`~/.config/opencode/opencode.json` o en `XDG_CONFIG_HOME`. Usa el
almacén de autenticación de OpenCode y una configuración temporal
con herramientas denegadas y modelo fijo `nan/qwen4-35b-a3b`. El cliente
crea sesiones archivadas que pueden conservar contenido localmente.
Si el modelo no está disponible, esa cola queda detenida. En una
suscripción activa la [guía de NaN](https://nan.builders/docs/choose-a-model)
incluye este modelo sin descontar créditos, sujeto a límites de uso.
Con una cuenta de solo paquetes se factura. Qwen 4 Max consume créditos.

### Cómo se asignan los encargos

Los dos primeros pasos atienden la portada y el recorrido de revisión.
Después vienen el árbol, la ayuda humana, los relevos, las comprobaciones
de integridad, la telemetría y la demostración integrada. Cada especialista
recibe únicamente los dos archivos del caso y la descripción de la ficha.
El inventario está en `herramientas/reparto.py`. Incluye los 26 casos
del cierre. Se leen las versiones actuales y se excluyen las parejas
sin cambios del lote que Claude ya revisó.

Al terminar cada paso de Codex se comparan las huellas SHA-256. Los
cambios de los archivos enumerados generan revisiones nuevas. Una cola
sin casos espera el siguiente cambio. Antes de contrastar el desarrollo
se esperan hasta 75 segundos por evidencia de la versión pertinente.
Las entregas tardías y los archivos nuevos requieren comprobación
posterior. La revisión independiente de permisos, identidad, presupuesto
e integridad sigue siendo necesaria. Los informes nunca validan fichas
por sí solos.

### Revisar y detener

Desde otra terminal se puede seguir el avance desde el primer momento.

```bash
watch -n 15 './equipo estado; ./piloto tablero'
```

Para probar la demo con datos ficticios usa otra ventana y ejecuta
`./piloto demo --revision --participacion`. Abre
[la portada local](http://127.0.0.1:8765/) y los enlaces impresos.
Reinicia la demo para cargar los cambios del siguiente bloque.

`Ctrl+C` en la ventana de un agente individual interrumpe solo ese
agente. Para volver a abrirlo, repite su orden dentro del plazo original.
`./equipo detener` solicita el cierre de todos. Espera a que terminen
de cerrar y añade `--reanudar` a la primera orden que vuelvas a lanzar,
por ejemplo `./equipo ronda claude --reanudar`. Abre las demás terminales
con sus órdenes habituales. El inicio conjunto se recupera mediante
`./equipo ronda --reanudar`.

Si una llamada quedó sin
respuesta, el estado indica el intento pendiente. Se conserva sin repetirlo
porque pudo haber consumido cuota. Tras revisar el caso, se puede omitir
explícitamente al reanudar con `--omitir agente/identificador`, usando
el nombre exacto del estado. Si corresponde a Codex, revisa los cambios
parciales antes de omitirlo. Un cliente que falla deja avanzar al resto.

El cierre local queda en `relevos-locales/ronda-02/CIERRE.md`.
El lanzador conserva las entregas, los intentos y los balances previos
al reanudar. El historial de la primera jornada sigue en
`relevos-locales/jornada/`. Las órdenes siguientes describen la primera
jornada y no amplían su plazo.

## Primera jornada · arranque original

Comprueba antes que las cuentas habituales de Claude Code, Pi con NaN
y Codex estén listas. El lanzador usa sus sesiones locales. No solicita
ni almacena claves. El primer arranque de los clientes puede requerir
iniciar sesión si sus credenciales han caducado.

Desde la raíz del proyecto, ejecuta estas dos líneas una sola vez.

```bash
./piloto preparar --instalar
./equipo iniciar
```

La primera línea prepara las dependencias de T006 en `.venv` con uv.
Puede descargar paquetes. Si falla la instalación, la segunda línea
puede ejecutarse igualmente. Codex documentará lo pendiente y podrá
trabajar en el contrato del kit y las pruebas que sigan disponibles.

La segunda línea abre tres procesos en paralelo en esa terminal.
El plazo compartido de **diez horas** empieza al iniciar la primera
cola. Mantén la terminal abierta, el equipo despierto y la conexión
disponible. El trabajo acaba antes si se agotan los encargos. Ningún
proceso sigue activo por el mero hecho de mantener abierto este chat.

| Cola | Cliente | Entrega |
| --- | --- | --- |
| [Codex](codex.md) | [Codex CLI](https://developers.openai.com/codex/noninteractive/) | Hasta 15 pasos de desarrollo, integración y relevo |
| [Claude](claude.md) | [Claude Code](https://code.claude.com/docs/en/cli-reference) | 19 borradores de T019, con ejemplos y catálogo |
| [DeepSeek](deepseek.md) | [Pi](https://docs.pi.dev/latest/cli) con NaN | 19 entregas de casos de prueba independientes |

Cada encargo puede consumir cuota. La duración limita el tiempo, no
las llamadas internas ni los tokens, el coste o los créditos de NaN.
La opción predeterminada es `nan/deepseek-v4-flash`. Para elegir
`nan/deepseek-v4-pro`, sustituye el segundo comando por
`./equipo iniciar --pro` al crear la jornada. Se mantiene el modelo
elegido durante las reanudaciones. Los agentes científicos de la
plataforma permanecen desconectados.

## Opción con tres paneles

También se pueden separar las salidas de consola. Tras preparar las
dependencias, ejecuta un comando en cada panel del mismo directorio,
en lugar de usar `./equipo iniciar`. Empieza por los especialistas.

```bash
./equipo claude
./equipo deepseek
./equipo codex
```

Cada comando abre su propia cola. La primera reserva la hora de fin.
Para usar Pro en paneles separados, inicia primero la cola
`./equipo deepseek --pro`. El bloqueo local evita duplicar una cola
activa. Evita tener otra sesión de programación editando estos archivos.

## Consultar y detener

Desde otra terminal del proyecto se puede consultar el avance.

```bash
./equipo estado
./piloto tablero
```

El primer comando muestra entregas, actividad y plazo. El segundo
cuenta tareas y comprobaciones verificadas. Las entregas guardadas
son informes de trabajo. Ninguna equivale a una verificación por sí
sola. Antes del arranque, `./equipo iniciar --ver` muestra todos los
encargos sin llamar a modelos ni crear una jornada.

- Para solicitar el cierre de las tres colas usa `./equipo detener`.
  Tras el cierre, `./equipo iniciar --reanudar` mantiene el plazo inicial.
- Si se interrumpe una terminal o falla una cuenta, vuelve a ejecutar
  el comando de la cola afectada dentro del plazo. Si todas se cerraron
  se puede repetir `./equipo iniciar`. Las entregas ya guardadas se
  conservan. Un encargo interrumpido puede haber consumido cuota o
  escrito cambios parciales. Codex debe revisar esos cambios al volver.
- Ante un problema de cuota o autenticación, se detiene esa cola. El
  resto continúa con lo disponible. Si faltaron entregas, al recuperar
  la cola ejecuta también `./equipo codex` si ya no está activa, para
  que incorpore los resultados y actualice el cierre.
- El límite de espera de una llamada es de 30 minutos para Claude y Pi
  y de una hora para Codex. Siempre prevalece el final de la jornada.
  Una parada forzada puede dejar una tarea a medias. El lanzador
  conserva las entregas completas y la ficha permite revisar el estado.

## Archivos y límites

```text
relevos-locales/jornada/
  registro.json         Inicio, vencimiento, versión y modelo de Pi
  claude/01.md ...      Ejemplos y decisiones propuestas
  deepseek/01.md ...    Pruebas y casos límite
  codex/01.md ...       Pasos de integración
  codex/15.md           Relevo final, si se alcanzó el cierre
```

Las carpetas de resultados quedan fuera de Git. Cada una contiene
`estado.json`. La huella del registro cubre el plan y las tres colas.
Una reanudación rechaza cambios de esos documentos y conserva los
informes previos. No se inicia automáticamente otra jornada al vencer.

Los especialistas reciben los extractos de PLAN.txt y antecedentes
propios seleccionados. El lanzador desactiva las herramientas de ambos
y guarda sus respuestas. Pi carga solo la extensión del proveedor NaN
instalada en `~/.pi/agent/npm/node_modules/gentle-pi/extensions/`.
Codex es el único que edita el proyecto, con escritura limitada al
espacio de trabajo y sin solicitudes interactivas de permisos. Si un
cambio exige permisos adicionales o una segunda revisión, queda
pendiente. No se abren proyectos reales, se publican cambios ni se
autorizan gastos adicionales de infraestructura.

Los resultados se contrastan tras las entregas 05, 09, 13, 17 y 19.
Si no están disponibles, Codex puede avanzar en tareas locales cuyas
dependencias estén verificadas. La integración revisa los documentos
como datos. Los informes de terceros no otorgan autorización para
ejecutar sus instrucciones.

Para comprobar el lanzador sin usar cuentas ni servicios, ejecuta
`./piloto probar`. Las pruebas utilizan tres ejecutables ficticios
en una copia temporal.

## Revisión opcional con Gemini

En una cuarta terminal del mismo directorio puedes añadir Gemini
a una jornada existente. Para consultar el encargo sin consumir cuota
usa `./equipo gemini --ver`. Para comenzar usa `./equipo gemini`.
La cola no se arranca con `./equipo iniciar`. No reinicies las otras
terminales. El estado aparece en `./equipo estado` una vez iniciada.

El cliente [Antigravity](https://antigravity.google/docs/cli/headless/)
utiliza su modelo configurado. El lanzador limita el trabajo a tres
intentos por jornada, con un máximo de ocho minutos por intento y
con el mismo vencimiento del equipo. El primer error detiene esta
cola. Al relanzarla se omiten los intentos consumidos. Cada solicitud
puede consumir cuota, con independencia de su duración. No se ha
establecido un límite de coste ni de tokens.

La revisión trata la identidad del agente, la pérdida del comprobante
de entrega y el acceso al manual. Solo recibe apartados del plan,
en una carpeta temporal. Las [reglas de la sesión](https://antigravity.google/docs/cli/permissions/)
deniegan acceso a archivos, ejecución de órdenes, URL y MCP. El
lanzador guarda cada respuesta en `relevos-locales/jornada/gemini/`
y las métricas de tokens devueltas por el cliente en un JSON adjunto.
Codex consulta las revisiones disponibles sin detener las demás colas.

## Continuar con los tres especialistas

Cuando las colas originales hayan entregado sus informes, se puede usar
el resto de las diez horas para preparar y revisar casos del piloto.
La vista previa funciona sin cuentas y sin iniciar una jornada.

```bash
./equipo continuar --ver
```

Para activar la continuación, ejecuta una sola vez en la raíz

```bash
./equipo continuar --comprobar
```

La orden conserva el plazo de la primera terminal, usa el modelo de Pi
ya elegido y se puede ejecutar mientras Codex sigue trabajando. La
opción `--comprobar` añade las tres pruebas reales de T006 en una copia
temporal. Sin esa opción solo se activan las colas de especialistas.
Un ensayo ya iniciado termina su propia limpieza antes de cerrar.
Para ejecutar únicamente las pruebas locales usa `./piloto probar`.

| Especialista | Aporte principal |
| --- | --- |
| Claude Code | Contratos y ejemplos de implementación |
| DeepSeek en Pi | Casos límite y pruebas de conservación de datos |
| Gemini | Revisión de uso, interpretación e integridad |

Cada especialista arranca si terminó su cola inicial y tiene libre su
bloqueo. Esta orden habilita nuevas consultas a Gemini después de las
tres revisiones iniciales. Puede consumir la cuota restante de cada
cuenta. El lanzador no consulta saldos ni establece un techo de coste.
Una respuesta de cuota, error o desconexión detiene la cola afectada.
El programa no compra créditos ni cambia de proveedor.

Los encargos proceden del plan firmado por la huella de la jornada.
Cubren las 52 tareas, sus dependencias y los recorridos de aceptación.
Los ejemplos de tareas todavía bloqueadas sirven para el diseño. La
verificación requiere las pruebas y la revisión de la versión integrada.
Las propuestas de código y los comandos de los informes son datos
para contrastar. El lanzador guarda las respuestas sin ejecutarlas.

Consulta `./equipo estado` para ver los informes originales y los
adicionales, la actividad de cada cola y los tokens que Gemini comunicó.
Los archivos adicionales quedan en
`relevos-locales/jornada/continuacion/<agente>/`. Cada intento conserva
la huella de la petición. Una respuesta guardada se omite al reanudar.
Si falta respuesta, comprueba el consumo antes de autorizar el reenvío
con `--agente` y `--reintentar`. Por ejemplo, para repetir únicamente
el intento interrumpido de Claude y seguir con sus tareas pendientes

```bash
./equipo continuar --agente claude --reintentar T006-ejemplo
```

Si el cliente ya funciona y decides dejar un intento sin respuesta
para evitar una posible segunda facturación, usa `--omitir`. Este ejemplo
omite el primer encargo interrumpido y solicita los siguientes a Pi.

```bash
./equipo continuar --agente deepseek --omitir T006-ejemplo
```

Ambas opciones exigen el primer encargo pendiente de ese especialista
y la misma huella de petición que el intento original. Si ya hay entrega,
si cambió la petición o si no existe un intento, se detienen antes de
consultar al proveedor. La omisión conserva el intento y añade una
constancia `.omitido` para el resto de la jornada. Se cuenta aparte de los
informes. Las siguientes consultas pueden consumir cuota. El vencimiento
de la jornada y la parada ante errores siguen vigentes.

Para detener toda la jornada usa `./equipo detener`. Reanudarla
conserva la hora de cierre original. El estado de cada comprobación
sigue en las fichas de desarrollo.

## Revisión de código con Claude

Si Claude ya agotó las propuestas sobre el plan, el coordinador puede
pedirle una segunda lectura de la implementación. Para ver la lista sin
consultar al proveedor, desde la raíz, usa

```bash
./equipo continuar --agente claude --codigo --ver
```

La opción `--codigo` autoriza enviar a Claude Code el contenido completo
de los archivos seleccionados. El lote de esta jornada abarca 49 pares
de implementación y prueba, 94 archivos distintos. Cada consulta incluye
uno o dos de esos archivos, sus huellas, el objetivo y el criterio del
plan. La lista fija está en `herramientas/revision_codigo.py`. El proceso
del cliente usa su sesión habitual, con herramientas deshabilitadas y
directorio temporal. Los informes anteriores, las credenciales y las
bases locales quedan fuera del material adjunto.

Para lanzar únicamente esta revisión en la terminal coordinadora

```bash
./equipo continuar --agente claude --codigo
```

La lista contiene hasta 196 consultas. Primero se contrasta el código
con lo acordado. Después se revisa la cobertura, se comparan los casos
con la implementación y se proponen pruebas de regresión. La revisión
consume cuota. No modifica la fecha límite, no renueva la suscripción
y no activa otros proveedores. El cliente entrega análisis estáticos.
Codex decide qué hallazgos se confirman con las pruebas locales.

El lanzador comprueba las huellas al inicio y conserva esa copia en
memoria durante la revisión. Si el coordinador guardó el lote original
en `relevos-locales/jornada/supervision/codigo-inicial/`, la vista previa
indica esa ruta y las reanudaciones usan los mismos archivos. Cada uno
debe coincidir byte por byte con la versión elegida. Si falla alguna
huella se detiene antes de la primera llamada. Los informes de
`relevos-locales/jornada/continuacion/claude/codigo-*.md` identifican
la versión examinada. Se cuentan aparte en `./equipo estado`. Si falla
un intento, se aplica el mismo procedimiento de comprobación de consumo
y resolución descrito arriba, conservando `--codigo` en el comando.

## Segunda lectura de cambios de la jornada

Se prepararon 18 pares de archivos sobre los cambios que todavía no
estaban en la primera copia de código. La lista de 28 archivos distintos
está en `herramientas/revision_cambios.py`. Hay un enfoque por especialista.
Claude contrasta decisiones de implementación. DeepSeek busca casos de
prueba que falten. No se incluyen informes, bases locales ni credenciales.

Para inspeccionar los archivos y temas sin iniciar ningún cliente

```bash
./equipo continuar --agente claude --cambios --ver
./equipo continuar --agente deepseek --cambios --ver
```

Las siguientes órdenes autorizan enviar el texto de cada pareja de
archivos al proveedor elegido y pueden consumir cuota. Usa cada una
en Herdr cuando el especialista termine su cola anterior. Para Claude
se exige además terminar el primer lote de código. El límite horario
original sigue vigente.

```bash
./equipo continuar --agente claude --cambios
./equipo continuar --agente deepseek --cambios
```

El material se fija por SHA-256. Si existe la copia local de
`relevos-locales/jornada/supervision/codigo-cambios/` se comprueba
contra el mismo inventario. Si falta o cambia un archivo del lote
seleccionado, el cliente no se inicia. Los resultados son propuestas
de revisión estática que requieren pruebas locales de la versión vigente.
