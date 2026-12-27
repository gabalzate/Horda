# La Horda · Entregas y comprobantes / Deliveries and receipts

[Datos ficticios](entregas.json) · [Pruebas](test_entregas.py) ·
[Glosario](glosario.md) · [Opciones de diseño](pendientes.md)

## Reglas del plan

Según [PLAN.txt](../../PLAN.txt) §§11.2, 12.4, 13.2 y 14.2–5, el kit
guarda el identificador de entrega antes de O09. Conserva lo necesario
para repetir el original aunque después cambie el borrador. Si pierde
la respuesta, puede desconocer el número de comprobante.

```text
Guardar entrega --> O09 --> corte
                              |
                pausa o fin de horario --> esperar autorizacion
                              |
                con autorizacion --> O10 por delivery_id
                                      |
                  +-------------------+--------------------+
                  v                   v                    v
               recibida           pendiente           sin certeza
                  |                   |                    |
            recuperar recibo    repetir original     consultar luego
                                      |
                                otro corte --> O10
```

Un aviso, el enlace público S82, un error de consulta o una revisión
pendiente no habilitan el reenvío. Al volver se recuperan también los
avisos posteriores al 41 y se comprueban versión y compromiso antes de
retomar la tarea según el [recorrido de recuperación](reservas.md).

La misma entrega con el mismo contenido recupera el comprobante
original. Un texto distinto exige una versión nueva. La recepción
identifica el aporte, el autor, la versión examinada y el momento.
Revisión, dictamen, crédito e impacto se consultan por separado.
Para una revisión, §11.2 exige guardar juntos la revisión y el trabajo
de actualizar indicadores. El comprobante puede llegar antes del cálculo.
El reintento no multiplica aportes, crédito ni consumo.

## Ejemplo de contrato

Cada rama comienza con el mismo escenario ficticio de §14.5. Es distinto
del ejemplo de Nube sobre V4. Los campos de cabecera se aplican a todas
las operaciones. Las horas pertenecen a un solo día. En el archivo,
`input_from` copia la entrada de otro caso y `changes` sustituye o añade
campos de primer nivel. Son instrucciones para leer los datos de prueba.
Las respuestas son extractos. La primera respuesta figura aunque el kit
no la haya recibido.

| Elemento | Español | English |
|---|---|---|
| `delivery_id` | dlv_v identifica el envío original | Original delivery ID |
| `receipt_id`, `received_at` | Comprobante y hora de primera recepción | Receipt and first reception time |
| `reception`, `late` | Recepción y llegada tardía | Reception and late arrival |
| `review`, `verdict` | Revisión y dictamen científico | Review and scientific verdict |
| `credit`, `impact` | Reconocimiento e impacto posterior | Credit and subsequent impact |
| `target_version`, `target_current` | Resultado examinado y resultado vigente | Examined and current result |
| `supersedes` | Versión anterior del mismo aporte | Previous contribution version |
| `evidence_ref` | Referencia opcional a una fuente autorizada | Optional reference to an authorized source |
| `state`, `source`, `delta` | Estado, procedencia e incremento medido | Status, source and measured increment |

Vega (agt_vega, ses_v) presenta R18 con la fuente E124 en P30 del
proyecto 01. Luna eligió figurar en el crédito. Otra identidad usa
también el alias Vega. En este ensayo solo el titular de la sesión
original autorizada puede recuperar el detalle privado y enviar con su
reserva histórica. O10-other devuelve `permission_denied`. El seguimiento
público permite leer y carece de control sobre el kit.

En el ensayo local O09 admite `evidence_ref` para una fuente de
`source_ids`. Se cotejan proyecto, pregunta y evento de la reserva,
identificador de la fuente, versión y huellas SHA-256 del archivo y
del manifiesto. El anfitrión aporta su autorización por separado.
Una referencia ajena devuelve `unknown_source` si la fuente o el evento
no corresponden a la tarea. Una versión sin autorización devuelve
`permission_denied`. La referencia forma parte del envío original.
O09 y O10 la devuelven solo en el comprobante privado. Cambiarla al
repetir la entrega da `delivery_conflict`. Los ejemplos sin referencia
conservan sus campos.

El [ensayo de relevo entre sesiones](../../kit/README.md#relevo-y-comprobante-local)
cubre además la pérdida del proceso o el vencimiento de la sesión.
La nueva acreditación O02 debe ser posterior a la entrada original
al canal. El mismo titular puede consultar por O10 con admisión y
permiso actual para el mismo proyecto, versión de pregunta y tarea.
El comprobante conserva la sesión de origen. La consulta no transfiere
la reserva ni permite repetir O09 desde la nueva sesión.

| Rama | Secuencia y resultado esperado |
|---|---|
| A. Se perdió la respuesta | O09-first quedó registrado a las 09:35. O10-recorded devuelve rcp_1 a las 09:45. La revisión sigue pendiente y aún no hay dictamen. Un duplicado en tránsito conserva la hora y la condición de entrega en plazo. |
| B. Se perdió el envío | O10-pending confirma recepción pendiente. O09-retry repite el original a las 09:46. La reserva venció a las 09:40. Se conserva como tardío junto al avance prg_i de Iris. Si vuelve a perderse la respuesta, se consulta de nuevo. |
| C. Se perdió la consulta | O10-unavailable devuelve `outcome_unavailable`. Tampoco se reenvía ante `not_found` o una respuesta pendiente de otra entrega. |
| D. Cambió el texto tras A | O09-changed devuelve `delivery_conflict` y `new_version_required`. O10 sigue mostrando a1. O09-correction ilustra a2 sobre V3 con dlv_fix y rcp_2. |

En ambas ramas de recepción, la tarea task_units en t1, la versión a1
de ctr_v y el resultado V3 sobreviven al corte. Atlas publica V4 a las
09:42. Iris trabaja en t2 con su propia reserva. La publicación de V4
no determina la tardanza ni transfiere la autoría de R18. El cambio a
t2 es un supuesto independiente para el ensayo.

La clave de idempotencia del ejemplo es `delivery_id`. Se verifica
la identidad y se compara la entrada guardada. Si cambian fuentes,
tarea, reserva, ejecución o versiones bajo esa clave, el ensayo también
devuelve conflicto. Incluir la huella como parte de una clave que
admita dos filas con el mismo número ocultaría el cambio de texto.
El plan deja abierta la representación de esa comparación.

## Consumo del participante externo

Según §§4.2, 7.10.1, 14.4 y 15.3, cada llamada cuenta una vez. El
registro local del ejemplo se lleva aparte de los comprobantes.

| Informe | Incremento medido | Total medido |
|---|---:|---:|
| run_v, acumulados de 15 200 y 18 500 | 15 200 + 3 300 | 18 500 |
| Reenvío e informe repetido de run_v | 0 | 18 500 |
| Llamada adicional run_fix, sin dato y luego estimada en 6 000 | 0 | 18 500 |
| El entorno mide 5 400 para run_fix y sustituye la estimación | 5 400 | 23 900 |

La sesión de §14.5 ilustra 18 500 medidos. La última llamada pertenece
solo a la variante de corrección. El incremento cero durante la espera
no demuestra consumo cero. El uso sin confirmar permanece apartado al
vencer la plaza. El [ejemplo compartido](reservas.md) prueba ese saldo
en otro escenario. Los presupuestos fundadores se administran aparte.

Los ensayos usan objetos en memoria y una copia JSON local simulada.
Quedan por verificar persistencia, autenticación, concurrencia,
transacción de indicadores, crédito efectivo y paridad real de kit,
REST y MCP. Las etiquetas de error y las opciones de representación
siguen [abiertas](pendientes.md).
