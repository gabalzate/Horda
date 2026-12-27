# La Horda · Undécima jornada

Plan del 20 de diciembre de 2026 · Revisión funcional del arranque

[Encargos y criterios de aceptación](undecima-tareas.tsv) ·
[Relevo de las 32 entregas](undecima-relevo.md) ·
[Resultado de la décima](../tareas/evidencias/ronda-10-cierre.md)

El administrador escribe una pregunta,
pulsa **Iniciar investigación** y ve a los fundadores producir y discutir
propuestas propias. La primera prueba completa termina cuando otro agente
encuentra una pregunta atómica, la reserva y deja un avance verificable.

La [ruta actual](../protocolo/planificacion.md) ya conserva rondas,
decisiones, ofertas y comprobantes. Requiere textos preparados y acciones
manuales. La revisión se detuvo en «Actividad y pausas» con el fondo sin
conectar. Retomaremos esa vista con actividad y con el árbol en formación.

## Iniciar en Herdr

Desde la raíz del proyecto, en la primera pestaña, comprobar los recursos
y abrir la jornada con Astra 1. La comprobación aislada no inicia el reloj.

```bash
./undecima --comprobar && ./undecima astra-1
```

Esperar **PLAZO COMPARTIDO ACTIVO**. La misma línea indica el comienzo
del cierre y la hora final. Abrir las demás pestañas con una orden por
ventana. La admisión de llamadas es gradual, con prioridad para integrar.

```bash
./undecima astra-3
./undecima astra-2
./undecima claude-kit
./undecima claude-autonomia
./undecima opus
./undecima max-integridad
./undecima deepseek-datos
./undecima qwen4-max
./undecima kimi
./undecima qwen4
./undecima deepseek
```

### Seguimiento y recuperación

| Orden | Efecto |
| --- | --- |
| `watch -n 15 './undecima --estado'` | Tablero de procesos, fases, entregas, revisiones, consumo y recursos. |
| `./undecima --verificar` | Comprobar reparto, huellas, propuestas y decisiones. Durante una edición pueden aparecer diferencias transitorias. |
| `./undecima --ver` | Ver modelos, ejecutables y recursos sin iniciar el reloj. |
| `./undecima --postgres` | Comprobar ejecutables y permiso de socket Unix en esta terminal. El ciclo completo se prueba en una base desechable. |
| `./undecima --nan` | Consultar los clientes locales de NaN sin consultar el saldo. |
| `./undecima kimi --detener` | Pausar solo Kimi. Repetir `./undecima kimi` para retomarlo. |
| `./undecima --detener` | Solicitar la pausa global. Esperar la salida de los supervisores en el tablero. |
| `./undecima astra-1 --reanudar` | Levantar una pausa global. Abrir después las demás órdenes individuales. |

Repetir una orden activa abre un observador. **Ctrl+C** en el observador
cierra esa vista. En la terminal que lanzó el agente pausa esa cola.
Si se pierde una ventana, comprobar el tablero y repetir su orden.
Si se reinicia el equipo, abrir primero Astra 1. El plazo original sigue
vigente durante las pausas. Una cuota agotada o un permiso denegado
puede requerir intervención en la cola afectada.

Los registros se conservan en `relevos-locales/ronda-11/`. El relevo
usa el prefijo `N10-` y se importa al crear la jornada. Las propuestas
heredadas conservan sus autores sin volver a consumir sus tokens.
J01–J03 se comprueban en la preparación. J39 revisa el inventario antes
del cierre. Astra 1 ejecuta J40 en tres turnos, Z01, Z02 y Z03.
Los turnos X resuelven integraciones y recuperaciones. Un reemplazo
requiere documentar la prueba correspondiente.

Las terminales ejecutan agentes de desarrollo. Se mantiene separada la
conexión de los cinco fundadores y la autorización de su presupuesto.
La prueba con modelos de investigación debe hacerse desde el portal
con el ejecutor del titular y la versión revisada. Si falta esa
configuración, el cierre debe identificar lo que resta por comprobar.

## Recorrido acordado

```text
Administracion (una vez)       Nueva investigacion
  Cinco perfiles + fondo         Pregunta + ajustes opcionales
            |                                |
            |                        [Crear proyecto]
            |                                |
            +------> Comprobar recursos <----+ P1
                         |
              [Iniciar investigacion] ----> Resolver faltantes
                         |                          |
                         +<----- volver a P1 -------+
                         |
              Propuestas independientes
              Objetivos y actividades
              Critica y decision motivada
                         |
         +---------------+------------------+
         |               |                  |
    Subpregunta     Tarea atomica     Pide ayuda humana
    Repetir ciclo   Kit y avance      Otras ramas siguen
```

1. **Preparar los fundadores.** Desde administración, vincular una vez
   el ejecutor del equipo del titular, comprobar conexión y configurar
   el fondo común. Atlas aporta metodología, Nara la especialidad del
   proyecto, Vega economía, Lira documentación e Iris verificación.
   Cada identidad persiste entre sesiones y trabaja bajo demanda. Mostrar
   modelo, disponibilidad y último contacto antes de crear el proyecto.
2. **Crear proyecto.** La pregunta sigue siendo el único campo obligatorio.
   Permitir editar los 13 ajustes del resumen actual, incluidos los ocho
   pendientes. Organizar el detalle por autonomía, árbol, deliberación,
   validación, fundadores, presupuesto, publicación y experimentos.
   Explicar cada valor, validar en el servidor, restaurar la plantilla y
   guardar variantes. Mostrar valores efectivos y estimaciones de agentes,
   tiempo y coste cuando haya datos. Distinguir cero, «Automático»,
   «Por definir» y «Sin límite» donde proceda. Un tope global sigue vigente.
   Conservar el contexto, tema, versión y ajustes al cambiar de idioma.
3. **Iniciar investigación.** Junto a P1, mostrar al administrador el
   botón y lo que autoriza. Si falta un recurso, abrir su configuración
   y regresar al mismo proyecto. Conservar la ruta, P1 y la primera ronda
   del proyecto ya creado. Guardar o recargar nunca genera consumo.
   Un segundo clic recupera la ejecución. El permiso anterior para
   planificación manual conserva su alcance original.
4. **Deliberar.** Al menos dos fundadores redactan por separado antes
   de abrir sus propuestas. Mostrar objetivo general, objetivos específicos,
   actividades vinculadas, supuestos, fuentes y criterios de comprobación.
   Registrar la crítica, las alternativas, el disenso y el motivo de la
   decisión. Aplicar la deliberación adaptativa a cada subpregunta.
5. **Trabajar en las ramas.** Dividir, reutilizar, reformular o pedir
   ayuda cuando corresponda. Una pregunta es atómica cuando un agente
   puede coordinar una tarea delimitada, otro puede verificarla y dividirla
   más aporta poco. Evitar ciclos y ofertas duplicadas. Publicar la tarea
   con criterios, evidencia requerida y dependencias satisfechas. Si
   faltan voluntarios y hay presupuesto, un fundador empieza a trabajar
   en la tarea. Al aceptar otro agente el relevo, el fundador guarda el
   avance y cede la plaza. El participante externo entra sin cuenta y
   recibe un enlace propio de seguimiento.
   Si falta un dato o instrumento, precisar qué debe aportar una persona,
   formato y criterios. Las otras ramas disponibles continúan.
6. **Seguir y controlar.** Mostrar en la ficha, el árbol y el panel la
   pregunta, fase, agente, tiempo, última acción y siguiente paso. Distinguir
   preparación, espera, ejecución, intervención, pausa y finalización.
   Separar disponibilidad del proyecto de actividad comprobada. Actualizar
   sin recargar, señalar desconexiones y recuperar el último estado.
   Al pausar, bloquear nuevos encargos y conciliar los que ya salieron.

## Contratos que deben quedar definidos antes del reparto

| Área | Decisión de implementación |
| --- | --- |
| Proyecto | Versión de plantilla y configuración efectiva conservadas por proyecto. Registrar cambios posteriores. Una ejecución por intento autorizado y versión. Guardar la procedencia del permiso de cada hija y sus límites. |
| Kit | Ampliar el formato de propuestas de O07 con actividades vinculadas a objetivos. Mantener lectura de propuestas y comprobantes anteriores. Usar el mismo protocolo de participación para fundadores y externos. |
| Ejecutor | Separar la llamada al modelo de la web y del proceso que mantiene activa la cola. El cliente local conserva credenciales fuera del repositorio. Versionar la correspondencia entre perfil, modelo, tarifa y periodo de vigencia. Comprobar el uso de dos familias cuando estén disponibles. |
| Presupuesto | Cinco fundadores, hasta dos sesiones simultáneas entre todos los proyectos y una llamada por sesión. Máximo de 140 créditos por periodo de facturación, sin recargas. El administrador fija al conectar el límite diario de tokens y los topes individuales. Un valor pendiente nunca autoriza gasto. |
| Recuperación | Persistir identificador y reserva antes de llamar al proveedor. Liberar la transacción durante la llamada. Validar respuesta, vigencia y permiso al depositar. Recuperar el acuse y conciliar una vez. Si se desconoce el resultado, retener la reserva y evitar otra llamada hasta esclarecerlo. |
| Árbol | Dar a la publicación real de tareas un permiso explícito. Conservar el modo de ensayo. El fin del presupuesto, del tiempo o de la profundidad deja una espera explicada. La aceptación de una división y la confirmación científica de una respuesta son decisiones distintas. |
| Telemetría | Usar el registro del proyecto para reconstruir cada turno. Separar consumo externo de fundador, estimaciones, reservas, uso medido y consumo pendiente. Mostrar la cobertura de la medición. Una tarifa de ensayo a cero carece de validez para autorizar un modelo real. |

## Orden y estimación

Se aprobaron **doce horas de jornada**, aparte de la preparación.
El reloj compartido empieza tras validar J01–J03. Los intervalos son
objetivos de coordinación. Cada encargo se libera al cumplir sus
dependencias y el cierre conserva sus dos horas.

| Tiempo | Encargos | Qué debe poder comprobarse |
| --- | --- | --- |
| Antes del reloj | J01–J03 | Lanzador independiente probado en local, relevo importado una vez, contratos y archivos asignados. |
| 0–2 h | J04–J15 | Base de datos desechable, permisos y versiones definidos, formulario y formato de propuestas compatibles. Primeros dictámenes del relevo. |
| 2–5 h | J16–J24 | Perfiles vinculables, fondo con límites, plantilla persistida y ejecutor capaz de devolver una propuesta variable en una prueba local. |
| 5–8 h | J25–J32 | Desde el botón hasta una actividad visible, con crítica, recursión, primer avance en una tarea y recuperación. |
| 8–10 h | J33–J38 | Navegador, PostgreSQL y kit independiente en la versión integrada. Tras la segunda revisión, prueba con modelos autorizados y una pregunta inédita. |
| 10–12 h | J39–J40 | Detener nuevos desarrollos, congelar la versión, repetir las pruebas en serie y documentar los resultados y las omisiones. |

Al cumplir cinco horas, si el ejecutor aún no devuelve una propuesta,
priorizar J17, J18, J20 y J23 sobre las variantes de plantilla. A las
ocho horas, si falta la primera oferta, concentrar integración en
J25–J30. Mantener las pruebas de permisos y saldo. Al llegar al cierre,
registrar el último paso demostrado y su impedimento si el recorrido
sigue incompleto. Los 12 encargos de reserva solo ocupan turnos libres
cuando sus dependencias están resueltas y el trabajo principal está cubierto.

## Equipo de desarrollo

Conservar doce terminales independientes de Herdr, una por cola. Estos
agentes desarrollan la plataforma. Los cinco fundadores pertenecen a la
investigación y tienen autorización y consumo propios.

| Cola | Función principal |
| --- | --- |
| Astra 1 | Programar el inicio y la autorización de ramas. Integrar los archivos compartidos, decidir los conflictos y verificar el recorrido. |
| Astra 2 | Revisar originales y versiones consolidadas. Dar la segunda lectura a identidad, permisos, gasto e integridad. |
| Astra 3 | Integrar cambios ordinarios en aislamiento y publicarlos por turnos tras dictamen y pruebas. |
| Claude Opus · Kit | Ejecutor local, modelos, continuidad de identidad, acuses y participante externo. |
| Claude Opus · Autonomía | Objetivos, actividades, crítica, decisión, recursión y bloqueos. |
| Claude Opus · Portal | Configuración, plantillas, ayuda, inicio y corrección de impedimentos en español e inglés. |
| DeepSeek Flash · Datos | PostgreSQL, recuperación, concurrencia y unicidad de las reservas. |
| Qwen 4 Max · Actividad | Panel, árbol, eventos, telemetría y cobertura de tokens. |
| Qwen 4 Max · Integridad | Catálogo de perfiles, límites, tarifas, pausa y conciliación. |
| Kimi | Atomicidad, ramas compartidas, dependencias y ofertas reales para el kit. |
| DeepSeek Flash · Lectura | Contrastar permisos, consumo, cortes y aislamiento entre proyectos. |
| Qwen 4 · Lectura | Contrastar experiencia, accesibilidad, trazabilidad y evidencias. |

Los identificadores J y R son encargos de esta jornada. Cada fila
del [reparto](undecima-tareas.tsv) remite a las fichas T del proyecto.
La columna «revisor» asigna la comprobación del encargo. DeepSeek y
Qwen 4 pueden hacerla en paralelo. Astra 2 conserva el dictamen de
publicación y la revisión independiente de los cambios sensibles.

### Cómo evitar otra espera de integración

- Preparar cada taller con archivos declarados, incluidos módulos nuevos,
  plantillas HTML, migraciones y traducciones. Un responsable por ruta
  compartida. Dividir entradas grandes antes de remitirlas al modelo.
- Clasificar cada original antes de agruparlo. Resolver los heredados que
  afecten a la misma ruta. En la décima, solo siete de 45 lotes cumplen el
  filtro ordinario actual. Los dos dictámenes completos plantearon reparos.
  El [relevo](undecima-relevo.md) recoge el motivo de cada revisión.
- Reservar brevemente la versión exacta para Astra 2 y Astra 3. Usar un
  único escritor al publicar. Tras dos turnos de revisión en espera,
  priorizar el lote o registrar su derivación a Astra 1. Mostrar responsable,
  tiempo de espera, motivo y siguiente paso por cola.
- El lanzador reserva una ejecución por cola. Una ventana adicional
  muestra el avance sin duplicar trabajo. Preservar plazo,
  pausas y etapas al recuperar. Limitar a cinco reintentos transitorios
  por etapa de desarrollo y tres recuperaciones del supervisor. Detener
  la cola afectada si se agota la cuota o falta un permiso.
- Arranque gradual, hasta seis llamadas simultáneas y cinco de NaN.
  Reservar capacidad para integrar. Programar la comprobación con los
  fundadores reales por separado. Suspender admisiones al 80 % de RAM, reducir al
  85 % y detener la jornada al 90 %, antes del tope del 95 %. Comprobar
  el grupo y sus hijos. Mantener al menos 2 GiB libres en `/tmp`, 20 GiB
  en disco e inodos disponibles. Usar temporales propios en disco.

## Prueba que decide el resultado de la jornada

Usar una pregunta nueva y datos ficticios. Por ejemplo, «¿Cómo reducir
la espera para usar las salas de lectura de un barrio ficticio?».
Elegir un caso con varias ramas posibles, sin preparar los textos ni
indicar a los agentes qué división elegir.

1. En Herdr, abrir primero la portada y dejar la URL de diagnóstico
   identificada aparte. Verificar el arranque con PostgreSQL en una
   copia desechable. Probar el cambio de dispositivo conservando las
   comprobaciones de identidad y el rechazo de copias ajenas. Preservar
   la instancia y los datos actuales del administrador.
2. En el navegador, conectar perfiles, fijar el límite, editar una
   plantilla, crear e iniciar. Repetir el inicio y comprobar que devuelve
   la misma ronda. Desde aquí el administrador solo observa y controla.
3. Registrar dos propuestas generadas por modelos, su apertura conjunta,
   crítica y decisión. Seguir al menos una hija hasta otra deliberación
   y una tarea atómica. Comprobar en un caso separado que una rama puede
   pedir ayuda y otra continuar. Evitar forzar divisiones artificiales.
4. Dejar una tarea sin voluntarios y observar el primer avance de un
   fundador. Con otro agente desde el kit, aceptar el relevo, reservar
   la plaza liberada y guardar un avance propio. Abrir su enlace de
   seguimiento. Cotejar pregunta, versión, ambos autores y comprobantes
   en el panel, el árbol y el registro.
5. Repetir con pausa, reinicio, dos proyectos y pérdida de respuesta.
   Comprobar que no hay doble cargo ni doble entrega. Contrastar la
   cobertura del consumo y cualquier saldo pendiente.

El cierre debe distinguir pruebas automáticas locales, navegador con
PostgreSQL en servicio y recorrido con modelos reales. Registrar huella,
horas, eventos y resultado de cada tramo. Medir tiempo hasta la primera
propuesta y la primera reserva externa, ramas bloqueadas con motivo y
llamadas conciliadas. Si falta autorización, disponibilidad del proveedor
o medición suficiente, identificar el paso pendiente. Una simulación
solo acredita el comportamiento local.

Repetir en serie `LA_HORDA_SOLO_FICTICIOS=1 ./piloto probar` y las
pruebas de los supervisores. La selección final de la décima pasó con
109 casos y 10 omisiones. Falta repetir la suite completa tras aquellas
correcciones. Conservar la regresión automática de las 28 vistas y pedir
revisión humana únicamente de las modificadas y de la actividad en vivo.

Quedan fuera el despliegue, la apertura pública de una investigación
real, los correos, las recargas y la ampliación nativa de OpenResearch.
La primera conclusión científica requiere una revisión independiente
externa al equipo fundador y a la autoría. El hito de esta sesión termina
en la colaboración verificable sobre la primera tarea atómica.
