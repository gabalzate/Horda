# La Horda · Cierre de 13C y base de la jornada 14

El 22 de diciembre de 2026, el cierre de 13C registró 420 turnos,
cuatro de quince encargos validados y una recepción bloqueada.
La versión `560d7bd7eaec` tuvo cinco fallos en 1.198 casos de Z01 y
seis omisiones documentales previstas. Se conservan el registro y
el resultado originales. Las cuatro integraciones anteriores tienen
[traza propia](fase-13c-integraciones.json).

## Correcciones y evidencia local

| Unidad | Fallo observado | Acción verificada | Casos dirigidos |
| --- | --- | --- | ---: |
| R01 | Medición de una liquidación tardía | Atribuir el intento por reserva, conservar el corte anterior y contrastar la identidad completa al liquidar | 65 |
| R02 | Dos recorridos de relevo y una oferta desfasada | Admitir el original anunciado con alcance comprobado, conservar la plaza sucesora y probar el rechazo de una versión ajena además de la lectura histórica | 36 |
| R03 | Una revisión sobrepasaba el límite de bytes del inventario | Separar archivos completos con huellas propias y conservar el límite | 39 |

En R02 la bandeja verifica la existencia y la huella del anuncio al
recibir la entrega. No acredita una hora anterior al vencimiento.
Las comprobaciones de titular, versión, permiso, estado del proyecto
y contenido siguen siendo necesarias.

La [lista de series y huellas](../../../apoyo14/reparadas.json)
identifica el estado de cada cambio y la versión sobre la que se
repitieron las tres series, `4fa04cef4b94`. Se usaron datos ficticios.
Los cinco casos fallidos también se repitieron juntos en una copia
aislada con el ejecutor de la nueva jornada. Pasaron los cinco sin
omisiones. La copia temporal de esta comprobación se alojó en /tmp.

La primera comprobación de la jornada reúne los cinco casos, el ciclo
del servidor y los cuatro de conciliación en PostgreSQL. La regresión
completa volverá a ejecutarse al congelar. Este informe no acredita el
arranque del proveedor ni la recepción del recorrido J38.
