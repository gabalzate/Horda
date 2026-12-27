# La Horda · Jornada 14 · Del botón de inicio al árbol

**Aprobada el 22 de diciembre de 2026.**
El punto de partida es el cierre de programación de 13C. La revisión
general y la recepción tienen su propio resultado. Este documento no
las da por superadas ni modifica el estado de las fichas.

**Actualización del corte.** El cierre efectivo de 13C llegó a 420
turnos. Z01 terminó con cinco fallos entre 1.198 casos y seis omisiones
documentales. La recepción quedó bloqueada. Se aplicaron y revisaron
[tres correcciones](../tareas/evidencias/fase-13c-cierre.md). La nueva
regresión y la recepción siguen pendientes. El [lanzador de la jornada
14](../../apoyo14/README.md) comprueba ambas versiones antes de empezar.

## Qué debe poder hacer el titular

1. Crear una pregunta nueva, asociar Atlas y Nara y ver por qué cada
   agente está disponible o bloqueado. Verificar que conectar y recargar
   dejan el contador de envíos en cero.
2. Iniciar desde P1 con permiso explícito. Seguir en el mismo proyecto
   las propuestas independientes, su apertura conjunta, la crítica y
   la decisión. Ver los objetivos generales y específicos, las preguntas
   hijas y, cuando corresponda, una pregunta atómica con una oferta.
3. Pausar y retomar sin duplicar llamadas ni cargos. Comprobar que un
   agente externo puede elegir una hoja y recuperar su comprobante.

En desarrollo se usará el portal existente y transporte local inyectado.
La pregunta de prueba será inédita y ficticia. Se comprobará también un
desacuerdo o una petición de intervención humana. Una pregunta atómica
puede estar abierta. No se dará por resuelta por el hecho de ser atómica.

## Punto de partida verificable

La [traza de 13C](../tareas/evidencias/fase-13c-integraciones.json)
enlaza cada propuesta integrada con su versión anterior, sus archivos,
el último corrector, la integración, la revisión y las dos series de
pruebas dirigidas. Las huellas son SHA-256. La revisión de Git figura
por separado en el procedimiento propuesto más abajo.

| Hora de Bogotá | Encargo validado | Versión abreviada | Casos en cada ejecución |
| --- | --- | --- | ---: |
| 07:33 | P06 · Elección y relevo de una hoja | `3d35946b42d1` | 36 |
| 07:40 | P03 · Reservas y consumo de fundadores | `b0ddb98f44cc` | 66 |
| 07:58 | P04 · Autorización del titular | `c5aee1ecf740` | 31 |
| 08:24 | P11 · Conciliación y concurrencia | `560d7bd7eaec` | 66 |

El relevo acumuló 418 turnos hasta la congelación. Hubo 212 después
de la última validación sin otra integración aprobada. De 123 intentos
de revisión, 109 devolvieron el cambio, 13 llegaron a pruebas y uno
venció. Nueve de esas 13 candidatas fallaron en pruebas. Una misma
tarea puede tener varias candidatas. Estos recuentos explican el coste
del proceso, pero no miden el avance del producto.

## Los 11 encargos abiertos del recorrido

La columna de dependencias indica lo que todavía faltaba validar al
congelar la versión. Los seis borradores coinciden con sus archivos de
partida en ese corte. Se volverán a comprobar antes de usarlos.

| Orden | Encargo | Estado inicial | Falta para integrar | Resultado que debe demostrarse |
| --- | --- | --- | --- | --- |
| Primero | P01 · Transporte | Corregir | Resolver el conflicto con la prueba histórica | Una llamada por intento, medición atribuible y ninguna repetición incierta. |
| Primero | P02 · Deliberación | Corregir | Acordar cómo validar referencias | Dos propuestas con objetivos, crítica al otro original y decisión con evidencia identificable. |
| En paralelo | P05 · Actividad | Revisar último cambio | Reproducir los fallos en su versión exacta | El panel conserva reservas válidas y protege los originales privados. |
| En paralelo | P14 · Cliente externo | Integrar corrección | Probar el arranque y la base privada | Elegir la segunda de dos hojas, retomar mediante MCP y REST y obtener un único cargo y comprobante. |
| Después | P07 · Motor | Borrador | P01, P02 | Avanzar desde P1 sin respuestas prefijadas y detenerse al retirar el permiso. |
| Después | P08 · Conexión | Sin iniciar | P01, P07 | Identidades y presencia por proyecto. Se puede programar tras P01. |
| Después | P10 · Crítica | Sin iniciar | P02 | Abrir solo con ambos originales y confirmar que la crítica es cruzada. |
| Después | P09 · Portal | Borrador | P05 | El titular configura los límites, inicia y revoca. Un tercero carece de ese permiso. |
| Después | P13 · Panel integrado | Sin iniciar | P05, P09 | Verificar actividad, reconexión, privacidad y ambas lenguas. |
| Después | P12 · Árbol | Sin iniciar | P07, P08, P10 | Dividir, limitar profundidad, gestionar espera humana y publicar una sola oferta por hoja. |
| Al final | P15 · Aceptación | Sin iniciar | P12, P13, P14 | Ejecutar el recorrido completo en un proyecto desde el formulario hasta el comprobante. |

### Cómo salir de las devoluciones

- **P01.** El ensayo `test_validate_full_o07_in_both_versions` de
  [test_kit_cliente.py](../../pruebas/test_kit_cliente.py) reutiliza
  identificadores. El contrato del borrador impide repetir el consumo.
  Reproducir el conflicto en una copia. Si se confirma, autorizar solo
  ese caso para usar un turno y una reserva por muestra. Conservar
  todas las aserciones históricas y probar explícitamente que repetir
  identificadores nunca produce un segundo envío. Revisión independiente.
- **P02.** Proponer que las citas estén vinculadas a identificadores de
  antecedentes autorizados. Acordar el formato con el motor y preservar
  la compatibilidad de propuestas anteriores. Comprobar procedencia,
  citas inventadas, signos y cantidades legítimas en ambos idiomas.
  Una coincidencia de identificador no acredita la veracidad de la cita.
  Si el sistema admite evidencia no autorizada, sigue bloqueado.
- **P05 y P14.** Los fallos medidos pertenecen a candidatas anteriores.
  Identificar primero la causa común de cada grupo de errores en la
  revisión vigente. Repetir un caso mínimo y luego la serie completa
  antes de pedir otra evaluación general. Conservar el aislamiento.

## Trabajo aprobado con un máximo de ocho horas

Los tiempos son puntos de control. El orden efectivo depende de las
pruebas. La meta de la primera hora es demostrar avance sobre P01 y
P02, con un resultado reproducible para cada bloqueo.

| Tiempo | Objetivo | Decisión |
| --- | --- | --- |
| 0–30 min | Leer el cierre 13C, verificar la base Git, recuperar los seis borradores y acordar los contratos | Si Z01 detecta una regresión de la base, reproducirla y corregirla primero en la vía afectada. |
| 30–90 min | P01 y P02 en paralelo con diagnóstico de P05 y P14 | Mostrar pruebas, cambios integrados y obstáculos concretos. Un bloqueo de alcance se eleva de inmediato. |
| 90 min–4 h | P07, P08, P10 y P09 según sus dependencias | Primer resultado visible en el portal con P1, dos fundadores y control de inicio. |
| 4–6 h | P12, P13, P14 y, cuando proceda, P15 | Segundo resultado visible en el mismo proyecto con crítica, árbol y relevo. |
| 6–8 h | Congelar una versión identificada, repetir la regresión Z01 y hacer la recepción independiente | Informar qué se puede usar, con los fallos abiertos. Si falta una condición, conservar el estado parcial. |

Si en 90 minutos ninguno de los dos bloqueos principales tiene una
solución reproducible, Astra 1 interrumpe la rotación de ambos y
revisa directamente el contrato o la prueba en conflicto. Los
trabajos independientes pueden seguir. La estimación no garantiza
que los once encargos terminen ese día.

### Reparto aprobado

| Responsable | Responsabilidad y entrega |
| --- | --- |
| Astra 1 | Resolver conflictos de alcance, decidir el contrato de P01 y P02 y programar P07 y P12. |
| Astra 2 | Integrar la vía de deliberación, motor y árbol. Repetir las pruebas sobre la versión publicada. |
| Astra 3 | Integrar transporte, portal y relevo. Coordinar con Astra 2 una sola publicación a la vez. |
| Astra 4 | Revisar de forma independiente riesgos y criterios de aceptación. Hacer la recepción de la versión congelada. |
| Opus proveedor | Corregir P01 y continuar con P08 cuando P01 esté validada. |
| Opus debate | Resolver P02 y desarrollar P10 tras validar P02. |
| Opus panel | Continuar P09 sobre el contrato de P04 y preparar el recorrido de P13. |
| Qwen 4 Max | Corregir P05 desde el inicio y trabajar en P13 cuando se libere su dependencia. |
| DeepSeek Flash | Contrastar desde el inicio P01 con P03 y P11 en una copia aislada. Entregar casos ejecutables de reintento y conciliación para el responsable de P01. |
| Kimi | Recuperar P14, aislar el fallo de arranque y verificar la selección y reconexión. |

Astra 1 asume P15. Cada archivo tiene un único editor por turno.
La integración de una corrección corresponde a otra persona o agente.
Las protecciones actuales de memoria, disco y temporales se mantienen.
Una terminal por agente y un máximo de ocho llamadas simultáneas.

### Controles del coordinador

1. Clasificar el bloqueo por causa. Si falta una ruta, detener los
   reintentos de esa tarea y pedir al coordinador un permiso acotado
   y auditable. Si se repite la misma objeción, acudir a Astra 1
   como máximo en la tercera devolución, incluso con huellas distintas.
2. Separar la revisión de seguridad para ejecutar pruebas aisladas
   de la revisión funcional completa. Pasar pronto las pruebas del
   cambio y de compatibilidad. Conservar el dictamen independiente,
   las pruebas sobre la versión exacta y su repetición al integrar.
3. Vincular cada objeción a un criterio, un caso reproducible o una
   justificación concreta del riesgo y un responsable. Diferir mejoras
   fuera de alcance. Mantener los bloqueos de integridad, privacidad,
   permisos, identidad, atribución, presupuesto y compatibilidad.
4. Mostrar cada 30 minutos qué conducta nueva se ha demostrado, la
   última integración, el motivo de cada espera y si hay pruebas
   anteriores a la candidata actual. Informar si una cola lleva 30
   minutos sin trabajo y podría ayudar en una tarea independiente.

## Trazabilidad en Git

Los [acuerdos de desarrollo](../../PLAN.txt) prevén un repositorio,
ramas por tarea y pruebas locales. GitHub Actions queda excluido.
El coordinador 13C guarda propuestas y evidencias en un registro local
excluido por [gitignore](../../.gitignore). Este registro por sí solo
no permite restaurar el repositorio desde otro equipo.

**Antes de tocar el historial**, verificar la raíz de Git, la rama,
el último commit y los cambios locales en la terminal del titular.
Si hay un repositorio, conservar su historial y separar el trabajo
previo del equipo. Si no lo hay, iniciar una base local en la raíz
correcta tras revisar el inventario. Documentar la relación entre
el primer commit comprobado y la huella de 13C. Evitar atribuir
commits retroactivos a las cuatro integraciones.

| Momento | Evidencia |
| --- | --- |
| Base | Identificador del commit, huella de la versión y resultado de Z01, con sus límites. |
| Encargo | Rama como `P01/transporte`, ficha relacionada, autor, responsable de integración y archivos autorizados. |
| Integración | Commit por cambio verificable, revisión independiente, pruebas, fallos y resultado de repetición sobre la versión publicada. |
| Cierre | Relación entre el commit final, las comprobaciones y el dictamen. Etiqueta de versión probada solo si se supera la recepción. |

Mantener fuera de Git las credenciales, las bases, los datos reales,
los registros brutos, el entorno virtual y las capturas privadas.
Seleccionar los archivos explícitamente y revisar el diferencial.
El envío a GitHub, el despliegue y la investigación son acciones
separadas. El lanzador de desarrollo no las inicia.

## El resto del inventario

El [tablero del piloto](../tareas/) contiene 52 fichas. En el corte,
32 estaban verificadas y 10 de 20 comprobaciones de aceptación
superadas. Las 20 fichas abiertas se reparten entre 2 en curso,
15 en revisión y 3 pendientes. Los encargos P01–P15 describen el
recorrido transversal de 13C y se solapan con las fichas históricas.

| Trabajo abierto | Prioridad del inventario | Momento propuesto |
| --- | --- | --- |
| T008 y T004 · Medición de NaN y despliegue de ensayo | A | Preparar en paralelo si hay acceso. El despliegue requiere una decisión separada. |
| T033–T036 · Importación nativa de OpenResearch, archivos, afirmaciones y reproducción | A | T033 es el primer desbloqueo de integridad. Requiere una ejecución terminada y autorizada. |
| T037–T041 · Objeciones, independencia, cierre, reapertura y consulta | A en T038–T040, B en las otras | Tras las verificaciones de integridad, antes de acreditar conclusiones. |
| T043–T045 · Contribuciones, publicación y exportación | A en T044, B en las otras | Tras T040 y T041. |
| T047, T048 y T050 · Estudio, panel y demostración completa | B | Cuando se disponga de la evidencia necesaria. |
| T049, T051 y T052 · Restauración, capacidad y apertura | A en T049 y T051, B en T052 | Con alojamiento y demostración validados. |

## Cuándo convocar al titular

Exigir 15 de 15 encargos, Z01 y recepción independiente sobre la misma
versión. Reservar de 60 a 90 minutos adicionales para la prueba real.
El titular creará su pregunta y decidirá el inicio de P1. Verificar
identidad, conexión, autorización, precios, saldo, exclusión de recargas
y límites al conectar. El primer envío requiere permiso explícito.
La prueba local no acredita la disponibilidad del proveedor ni
garantiza un resultado científico.
