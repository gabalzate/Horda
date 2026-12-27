# Despliegue y recuperación

Directorio reservado para la configuración y los ensayos de recuperación
de La Horda con datos ficticios. Las credenciales se conservan fuera del proyecto.

## T008 · Datos pendientes del alojamiento

| Comprobación de la cuenta | Evidencia que falta |
| --- | --- |
| Cuota libre del Space | Fecha, plan activo y capacidad disponible de CPU, memoria, disco y pods |
| Base privada | Lectura del mismo evento desde la web y el proceso de tareas |
| Persistencia | Versión, longitud y SHA-256 de una fuente leída por ambos procesos |
| Coste | Confirmación de que los recursos caben en la cuota existente |

La cuota libre sigue sin medir. Una medición local no permite deducirla.
Las comprobaciones posteriores de HTTPS, redespliegue, recuperación y carga
tienen sus propias fichas. No se han asignado servicios ni comprado recursos.

## T009 · Inventario y paso a T033

Se revisaron la demostración pública de nanochat y tres campos de la
salida de evaluación. El [inventario de C04](../docs/tareas/evidencias/T009.md)
registra la procedencia, los permisos y las omisiones. La importación
local por medio de `orx` y la comparación de C14 siguen pendientes.

Desde un proyecto de ensayo autorizado, consultar únicamente una ejecución
ya terminada. Guardar el identificador de proyecto, experimento y ejecución,
la versión de código, el entorno, las entradas, las métricas y los resultados.
Para cada archivo admitir una referencia autorizada, versión, tamaño, huella,
permiso de publicación y limitación para repetir el resultado. Separar lo
observado de lo declarado. Distinguir ausencia, exclusión y falta de permiso.
No copiar una exportación completa, registros privados, conversaciones ni
credenciales. No lanzar una nueva ejecución durante el inventario.

## Restauración local de T005

Desde la raíz con las dependencias de T006

```bash
.venv/bin/python -B -m pruebas.restauracion
.venv/bin/python -B -W error -m unittest -v pruebas.test_restauracion pruebas.test_restauracion_postgres
```

Ambos ensayos crean sus propios datos ficticios en directorios temporales.
Comparan registros y archivos con los del origen, con los escritores
detenidos. El ensayo SQLite guarda dos versiones y recupera la tarea
pendiente con un único resultado. El [informe de ejemplo](../docs/tareas/evidencias/T005.json)
incluye los identificadores generados para esa repetición.

El ensayo PostgreSQL compara las huellas de los archivos del clúster
cerrado y del almacén antes de abrir el destino en modo monousuario
con la misma versión. El origen y la copia intermedia ya no están
disponibles al consultar el destino. Esta prueba queda limitada a datos
de ensayo locales y no habilita un servidor reubicado. La copia del
alojamiento y su restauración independiente requieren T049.

## Contrastar ambas lecturas antes y después del reinicio

Ejecuta `.venv/bin/python -B -m pruebas.relevo` desde la raíz. El
ensayo local de T004 compara dos procesos web y dos de tareas con el
inventario de simulación fijado antes de empezar. E1 corresponde a F1
versión 1 de 47 bytes. F1 versión 2 pertenece a E2. Elegir la última
versión en todos los procesos constituye un error aunque coincidan
entre sí. El comprobante y la tarea de D1 también deben conservarse.
El resultado indica explícitamente `despliegue_verificado: false`.

Para completar C02 en otro entorno hay que cotejar las lecturas reales
con su inventario previo y comprobar el acceso privado, la URL HTTPS
de la web y la ausencia de URL pública del proceso de tareas. La prueba
local no realiza ninguna de esas conexiones.

## Comprobar un inventario de capacidad sin conexión

Desde la raíz, se puede probar el cálculo con cifras ficticias.

```bash
.venv/bin/python -B -m despliegue.capacidad < despliegue/simulacion.json
printf '{}\n' | .venv/bin/python -B -m despliegue.capacidad
```

El primer inventario ajusta exactamente el consumo previsto a la cuota
disponible del ejemplo. El segundo deja la capacidad desconocida. La
herramienta solo compara cifras y constancias aportadas por el operador.
No consulta el panel de NaN, abre conexiones ni crea recursos.

Para medir, toma [la estructura de ejemplo](simulacion.json) como plantilla
fuera del repositorio. Elimina **todos** los datos de simulación. Omite los
campos desconocidos o usa `null`. No incluyas claves, URLs privadas ni
archivos. Registra los datos de una misma comprobación.

| Sección | Datos necesarios |
|---|---|
| `origen`, `fecha_utc` | `medicion` o `simulacion` y fecha UTC en formato AAAA-MM-DD |
| `basic_activo`, `adicional_centimos_eur` | Confirmación de plan activo y coste extra total en céntimos sobre lo ya contratado |
| `limite`, `uso` | Cuota y recursos comprometidos fuera de la demanda del ensayo. CPU en milésimas de núcleo, RAM y disco en MiB, número de pods y volúmenes |
| `demanda` | Réplicas del ensayo, al menos una web y una de tareas. CPU y RAM por réplica. Discos y volúmenes adicionales sumados una sola vez |
| `lecturas` | Desde web y tareas, confirmar acceso privado. Comparar el mismo evento y versión, identificador y versión del archivo, longitud en bytes y SHA-256 calculado al leerlo |

Toma el uso previo al ensayo. Si las réplicas del ensayo ya están en
funcionamiento, descuenta del uso los compromisos que figuran en demanda.
Los picos de CPU instantáneos no permiten deducir la cuota libre.
Se supone un pod por réplica. Si la base privada ya está contabilizada
o es externa, indica cero réplicas, CPU y RAM en PostgreSQL. Incluye
cualquier gasto adicional, aunque corresponda a otro proveedor. La
prueba necesita las lecturas de ambos procesos también en ese caso.

La salida muestra el saldo y la demanda, los campos que faltan y los
conflictos conocidos. Un conflicto prevalece sobre una medición incompleta.
El código de salida 0 indica que se pudo evaluar el JSON, el 2 indica un
formato inválido. Incluso con `compatible_segun_declaracion` se debe revisar
la evidencia de origen. El programa siempre deja `autoriza_despliegue` en
`false`. T008 continúa pendiente de una medición real.
