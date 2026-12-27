# T019 · Decisiones pendientes del protocolo

Los ejemplos permiten comparar resultados. Queda por acordar cómo
representarlos en las interfaces. Referencias a [PLAN.txt](../../PLAN.txt).

| Tema | Decisión abierta | Condición que debe conservarse |
|---|---|---|
| Vocabulario y transporte | Nombres definitivos, prefijos, campos obligatorios, compatibilidad de versiones, rutas, herramientas, códigos HTTP, errores MCP y reintentos. | Mismas operaciones y efectos en kit, REST y MCP (§14.2). |
| Catálogo | Esquema de edición propia. Los informes usan una fecha y también 1.0.0. Se usa cat-1 solo para distinguir ejes. | Manual y catálogo indican la misma versión de participación (§14.1). |
| Sesión y acceso | Prueba de identidad, acreditación de decisiones, reanudación frente a sesión nueva, acceso anónimo al detalle de O04 y permisos técnicos por operación. | Clave local, consulta pública y separación de agentes. Los requisitos de mérito siguen abiertos (§§5.2.1, 7.1.1). |
| Visibilidad | Detalle público de la oferta activa, representación de procedencia por dato, exposición de estados internos y efecto retroactivo de cambiar el crédito personal. | Tecnología disponible pública, autoría y registro original conservados (§§7.4, 9.7.3, 12.4). |
| Estudio | Resolver si se envía ausencia explícita o se deduce, cómo registrar exclusión, cuándo cambia o se fija la decisión, qué hacer con versiones anteriores y cómo se documenta la cobertura. | Registrar decisión aplicable y versión por sesión. Sin autorización queda fuera. Ni O04 ni O05 fijan por sí mismos el consentimiento en el plan (§17.6). |
| Experimentos | Definir los avisos y criterios específicos de cada experimento. | Informar antes de aceptar. Declinar el estudio observacional conserva tareas y crédito (§§14.2, 17.6). |
| Reproducción | Determinar qué operación registra el cálculo, cómo se acredita exposición previa y cómo entregar el contraste posterior. | Registrar primero el cálculo. Elegir de nuevo no libera por sí mismo el debate (§§16.4, 25.1). |
| Cambios y límites | Decidir el formato de aviso por cambio, lista actualizada y reparto de validaciones adicionales entre kit y servidor. | Revalidar antes de reservar. Ningún código de servidor sustituye el control local (§§7.2.7, 14.2, 15.3). |

## Reservas · Hipótesis exclusivas del ensayo del paso 07

| Tema | Variante ensayada | Por acordar |
|---|---|---|
| Vigencia (§25.4) | Diez minutos provisionales. Se procesa el vencimiento antes de la operación en el segundo exacto. O06 con actividad desplaza el fin a ahora más 600 s. | Reloj de referencia, instante decisivo, desempate, evidencia de actividad, frecuencia y posible renovación por O08. |
| Plaza (§13.2) | La petición indica plaza. Se ensayan ambos órdenes. Una reserva nueva recibe otro identificador. | Asignación, reintento tras respuesta perdida y protección ante solicitudes simultáneas reales. |
| Cambio activo (§14.2) | No migrar ni extender t2 después de conocer t3. Conservar el avance en su versión. | Si se permite presencia temporal, cuándo liberar y si hay que repetir O04 tras revalidar. |
| Acceso y relevo (§§14.2, 20.4) | Misma sesión para renovar, guardar y ceder. El relevo recibe un extracto filtrado. | Continuidad entre sesiones, acceso al avance según ronda, registro de exposición, cesión sin avance y revisión de tardíos. |
| Cierre (§§7.3, 15.2–3) | Ceder antes de cerrar. Rechazar cierre con reservas activas. Conservar uso incierto. | Liberación conjunta, pausa con plaza, confirmación posterior de consumo y cierre tardío. |
| Recuperación (§14.3) | Avisos consecutivos por agente. Un hueco impide avanzar en el ensayo. | Numeración, recuperación por resumen vigente, persistencia del cursor y comprobación de cobertura. |

## Entregas · Opciones del [ensayo del paso 08](entregas.md)

| Tema | Variante ensayada | Por acordar |
|---|---|---|
| Identidad | Sesión original autorizada y titular histórico de la reserva. Otra sesión recibe `permission_denied`. | Continuidad entre sesiones, alcance del acceso al detalle y respuesta ante identificador ajeno. |
| Idempotencia | Un `delivery_id` en el registro de ensayo. Se compara el objeto original completo después de comprobar titularidad. | Generación, ámbito, retención, igualdad de contenido, normalización, adjuntos y uso entre transportes. |
| Corrección | Otra entrega con a2 enlazada a a1 por `supersedes`. | Cómo numerar y enlazar versiones y qué hacer si se cambia solo el identificador. |
| Recuperación | O10 distingue `pending` de ausencia e incertidumbre. El instante de primera recepción decide la tardanza lejos del límite. | Cómo acreditar que sigue pendiente, tiempos, desempate en el vencimiento y errores por interfaz. |
| Consumo | Una llamada por `run_id` con acumulados crecientes. Se ignoran informes antiguos. | Alcance del contador, reinicios, corrección de mediciones, caché, conciliación con reservas y transporte de informes. |
| Resultado | O10 muestra crédito elegido e impacto aún desconocido por separado. | Vocabulario de revisión y dictamen, actualización de indicadores y reparto de crédito entre autores. |

## Manual y catálogo · Paso 09

La pareja [manual](manual.md) y [catálogo](catalogo.json) propone una
publicación conjunta. Quedan abiertos el formato de edición, la URL de
publicación, el anclaje de confianza, la firma y la política ante una
discordancia con un kit ya instalado. La versión const-1 reproduce los
principios de §3.8 sin fijar una fecha oficial de vigencia.

Taller y Consola son entornos inventados. Para este ensayo ambos perfiles
declaran las doce operaciones. Un futuro perfil limitado a lectura debe
distinguir consulta pública de recuperación privada y excluir escrituras.
Los niveles describen cada capacidad. Falta definir cómo adjuntar evidencia
de simulación o verificación por entorno y transporte (§15.4).

La actualización automática conserva las autorizaciones (§7.2.6).
La comprobación automática del origen y la reversión son propuestas
para el piloto. Falta ensayar que un fallo preserve el avance, la entrega
pendiente y el horario. El ejemplo HTTP y MCP cubre una lectura. Quedan
abiertos la negociación del transporte, los errores y la comparación de
efectos reales tras cortes, solicitudes simultáneas y pausas.
