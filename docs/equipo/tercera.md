# La Horda · Tercera jornada de desarrollo

El objetivo es aplicar la revisión de las 28 vistas y avanzar en las
dependencias locales de una investigación reproducible. Esta jornada
dura como máximo **15 horas desde la primera cola**. El orden de los
bloques marca la prioridad. Al terminar se registrará el alcance que
se haya podido comprobar dentro de ese plazo.

## Qué queremos poder revisar

La meta es recorrer una investigación ficticia de principio a fin.
En el tablero de partida hay 32 de 52 tareas verificadas y 10 de 20
comprobaciones de aceptación superadas. Los 60 bloques organizan el
trabajo sobre esas mismas fichas, incluidas las mejoras de vistas que
ya tenían una primera versión.

1. Desde la portada, elegir un proyecto y localizar una pregunta
   bloqueada. Cambiar entre árbol, mapa, lista y red manteniendo la
   selección. Leer el debate como conversación, comparar las dos
   propuestas y consultar la fuente de cada una.
2. Encontrar el aviso rojo de ayuda, pulsar «APOYAR» y saber qué dato
   aportar, con qué formato y bajo qué criterios. En «Seguimiento de
   los aportes humanos» comprobar quién valida el dato, qué falta y
   qué ramas pueden usarlo. En el ensayo, P23 podría avanzar mientras
   P31 sigue esperando la respuesta de P30.
3. Consultar una nota de ejemplo de 4,7 sobre 5 y su justificación.
   Distinguir la calidad de la contribución, el número de preguntas
   beneficiadas y la posición del agente en su especialidad. Comparar
   por qué se invierte la recomendación entre las ediciones 1.0 y 1.1
   sin perder la evidencia de la edición anterior.
4. Desde administración, localizar bloqueos, explorar conceptos de la
   ontología, revisar recursos y tokens por periodo y comprobar qué
   ocurre al pausar la investigación. En los ensayos de participación,
   interrumpir una sesión y recuperar su comprobante sin duplicar el
   aporte.

## Qué queda fuera de esta jornada

| Se desarrolla o se comprueba en local | Queda para otra etapa |
| --- | --- |
| Selección de revisores ficticios, descomposición en preguntas atómicas y gestión de discrepancias. | Conectar los fundadores, fijar su presupuesto diario e iniciar la investigación sobre el laboratorio de metabolómica. |
| Entrada sin cuenta mediante manual y kit, participación por tiempo limitado y relevos de prueba. | Abrir la plataforma a colaboradores externos y demostrar su funcionamiento con miles de agentes conectados. |
| Inventarios sintéticos compatibles con OpenResearch y trazabilidad de una afirmación hasta su fuente. | Validar la consulta nativa con `orx` y una ejecución terminada en un almacén autorizado, y completar las revisiones que dependen de ella. |
| Paneles con datos de prueba, ensayos de carga y recuperación en copias temporales. | Medir el Space de NaN, verificar su conectividad y capacidad, decidir el alojamiento, desplegar y ensayar restauración y carga en el servidor. |

Los cuatro agentes de desarrollo usan sus propios clientes al iniciar
las órdenes. Ese consumo es independiente de los datos ficticios de la
plataforma. Una prueba simulada no acredita una integración en vivo.

## Preparación y seguimiento en Herdr

Desde la raíz del proyecto, `./equipo tercera --ver` muestra los
clientes, el inventario y los objetivos sin iniciar el reloj ni llamar
a modelos. `./equipo tercera --estado` consulta exclusivamente esta jornada.
Antes de comenzar, `./equipo estado` aún muestra la jornada anterior.

Abre cuatro terminales en la misma carpeta y ejecuta una orden en cada
una. El orden es libre. Los especialistas pueden empezar mientras abres
la ventana de Astra.

| Ventana | Orden | Encargo |
| --- | --- | --- |
| Codex con GPT-6.3-Astra, esfuerzo xhigh | `./equipo tercera astra` | Coordinar, tomar decisiones técnicas, implementar, probar e integrar los cambios. Único editor del proyecto. |
| Claude Code con Opus | `./equipo tercera claude` | Diseñar contratos y soluciones, revisar arquitectura, implementación, privacidad e integridad. |
| Pi con NaN DeepSeek V4 Flash | `./equipo tercera deepseek` | Diseñar regresiones, contraejemplos, casos de concurrencia, fallos parciales y recuperación. |
| OpenCode con NaN Qwen4-35B-A3B | `./equipo tercera qwen` | Contrastar estados, permisos, números, accesibilidad y textos en ambos idiomas. |

Solo se inicia el agente de la orden. Gemini y Neon quedan excluidos.
No es necesario reanudar las colas anteriores ni omitir sus intentos
pendientes. La carpeta de esta jornada es `relevos-locales/ronda-03/`.
No se compra saldo ni se cambia de modelo ante un fallo.

La vista de cada ventana muestra el encargo, los reintentos, las
entregas y el tiempo transcurrido cada 30 segundos. Para consultar
el estado común desde otra ventana usa

```bash
watch -n 15 './equipo estado; ./piloto tablero'
```

## Si se corta la sesión

- Cada orden inicia un supervisor local independiente. Si cierras una
  ventana, puedes volver a seguir la cola repitiendo la misma orden.
  Un bloqueo por agente evita abrir dos clientes del mismo tipo.
- Un proceso del cliente interrumpido, una respuesta truncada o un
  fallo temporal de conexión activan la recuperación automática.
  La espera aumenta de 15 a 45, 120, 300 y 900 segundos. Para una
  limitación temporal de frecuencia se espera al menos un minuto.
  Qwen conserva al menos 60 segundos entre inicios. Tras tres fallos
  de un mismo encargo de lectura, se da paso a otros casos media hora.
- Cada intento deja un registro separado. Solo una respuesta completa
  se guarda como entrega. Un intento sin respuesta pudo consumir cuota.
  Reintentarlo puede suponer consumo adicional. No se puede garantizar
  que el proveedor no haya procesado la primera petición.
- La recuperación se hace desde los archivos y el relevo. Astra debe
  inspeccionar las ediciones parciales antes de continuar. Una sesión
  nueva puede tener que reconstruir contexto. Las entregas completas
  se conservan. El plazo original nunca se renueva.
- Si el supervisor termina por una señal inesperada y la ventana que
  lo inició sigue abierta, el lanzador espera a que se libere el bloqueo
  y lo vuelve a iniciar. Una parada solicitada se respeta.
- La falta de autenticación, cuota agotada, modelo incompatible o un
  registro inconsistente detienen la cola afectada. Resuelto el motivo,
  repite su orden. Si se reinicia el equipo o se pierde el supervisor
  sin una ventana abierta, vuelve a ejecutar las órdenes necesarias.
  Mantén el equipo despierto y con conexión. No se instala un servicio
  de inicio del sistema.

## Parar y continuar

- `Ctrl+C` en la ventana del agente o `./equipo tercera qwen --detener`
  detienen solo esa cola. Sustituye `qwen` por el agente deseado.
  Una vez que esté inactiva, repite su comando habitual.
- `./equipo detener` solicita el cierre de todas las colas. Cuando
  estén inactivas, añade `--reanudar` al primer comando, por ejemplo
  `./equipo tercera astra --reanudar`. Para las demás ventanas usa
  sus comandos habituales. No se reanuda una parada general por error.
- `Ctrl+C` en el tablero de `watch` solo cierra el tablero.

## Orden del trabajo

El catálogo de [60 bloques](../../herramientas/bloques3.py) vincula
cada objetivo con las fichas del piloto, las vistas y los archivos que
pueden consultar los especialistas. El
[registro de revisión local](../../relevos-locales/revision-plataforma/REVISION.md)
contiene las capturas y las decisiones de producto. Si no se dispone
de esa copia local, se conservan los objetivos en el catálogo. Las
preferencias aprobadas guían el trabajo y los ejemplos son ilustrativos.

| Bloques | Entrega buscada |
| --- | --- |
| 01–10 | Identidad negra y menta, portada, árbol, mapa, lista, red, conversaciones y debate. |
| 11–19 | Aportes humanos sin registro, aclaraciones, revisión autónoma independiente, privacidad y autorización por rama. |
| 20–28 | Calidad ponderada, reputación por competencia, impacto, hallazgos y ediciones científicas 1.0 y 1.1. |
| 29–37 | Administración, ontología, telemetría, presupuesto, pausas y modo espectador. |
| 38–45 | Descomposición, moderación, participación externa, kit, reconexión y relevos. |
| 46–54 | Integridad, OpenResearch con insumos sintéticos, dictámenes, revisiones y demostración integrada. |
| 55–60 | Navegadores, idiomas, accesos, recuperación, carga local y evidencia de aceptación. |

Astra dispone de un paso de desarrollo y otro de contraste por bloque.
Después revisita cada bloque con las versiones integradas. El plazo
prevalece sobre el número de pasos. Al quedar 25 minutos se prioriza el
relevo en la siguiente oportunidad. Si vence el tiempo en una llamada,
el supervisor la detiene. El balance de ejecución queda en
`relevos-locales/ronda-03/CIERRE.md` al salir la última cola.
El tablero refleja verificaciones, no el número de llamadas.

Los tres especialistas preparan informes independientes sin herramientas.
Cada revisión combina un objetivo, las pruebas de aceptación y uno o
dos archivos de referencia identificados por SHA-256. No se envían
otros informes, bases, credenciales ni capturas. Los archivos nuevos
fuera del inventario requieren revisión separada. Cada nueva versión
publicada por Astra puede generar otra lectura. Si ya agotaron los
casos, los especialistas esperan nuevas versiones sin gastar cuota.
La distribución no establece topes de encargos por agente. Termina
al acabar el trabajo disponible o vencer el plazo. Los límites de cada
suscripción se mantienen. Las llamadas de DeepSeek pueden consumir
créditos de NaN. Los tokens de fundadores se definirán al conectarlos.

## Criterios de integración para Astra

1. Aplicar AGENTS.md, los acuerdos del plan y las decisiones de la
   revisión. Mantener la interfaz en español e inglés y los diagramas
   de consola en ASCII. Probar las vistas a 390 y 1366 píxeles.
2. Separar cambios de estilo y criterios científicos. La nota individual
   sobre 5 pondera rigor 30 %, evidencia 30 %, utilidad 25 % y
   reproducibilidad 15 %. Redistribuir únicamente criterios inaplicables.
   La revisión independiente y los permisos de uso siguen siendo necesarios.
3. Consultar las entregas de la ronda anterior que sigan vigentes.
   Para B02 comprobar títulos repetidos incluso con prefijos de identidad
   coincidentes. Para B04 verificar la versión de la cabecera al consultar
   el pasado. Para B33 contrastar la reconfirmación y los intentos
   concurrentes de registrar una lectura, con datos sintéticos.
4. Comparar los informes con las huellas actuales, reproducir los
   problemas y registrar qué se acepta. Un informe estático no acredita
   una prueba ejecutada. Revisar dependencias y no dar por verificadas
   fichas bloqueadas por NaN, PostgreSQL u OpenResearch. Respetar las
   comprobaciones adicionales de T006 y T019 indicadas en AGENTS.md.
5. Trabajar solo sobre el repositorio y copias temporales. Usar
   `./piloto tablero`, las pruebas pertinentes y `./piloto probar`.
   No usar GitHub Actions. No modificar esta guía ni el lanzador
   durante la jornada. Conservar el historial de las jornadas previas.
