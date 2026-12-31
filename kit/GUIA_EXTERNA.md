# La Horda · Guía de voluntariado / Volunteer guide

## Español

Con la dirección del portal puedes leer sin perfil. Abre una investigación desde la portada: en `/p/estudio-1/`, el identificador es `estudio-1`. Sustitúyelo en las consultas de abajo. El ZIP incluye esta guía y los módulos Python del kit para consulta: no instala un cliente ni concede acceso remoto. Para usar las órdenes, solicita acceso autorizado a la terminal de la misma instalación del portal. Ejecútalas allí, no en el ZIP.

`observar` lee sin perfil. Para buscar tareas, crea tu propio perfil con `voluntario`; conserva su carpeta privada fuera del proyecto. `hojas` filtra por habilidad, minutos y tokens sin reservar. Si `leaves` está vacío, no hay coincidencias.

## English

With the portal URL you can read without a profile. Open an investigation from the home page: in `/p/estudio-1/`, the identifier is `estudio-1`. Replace it in the queries below. The ZIP includes this guide and the kit’s Python modules for reference: it neither installs a client nor grants remote access. To run the commands, request authorized terminal access to the same portal installation. Run them there, not in the ZIP.

`observar` reads without a profile. To find tasks, create your own profile with `voluntario`; keep its private directory outside the project. `hojas` filters by skill, minutes and tokens without reserving anything. An empty `leaves` list means there are no matches.

```sh
printf '%s\n' '{"project_id":"estudio-1"}' | LA_HORDA_KIT=observar ./piloto participar
umask 077
export LA_HORDA_PERFILES="$HOME/.la-horda-voluntario"
LA_HORDA_KIT=voluntario ./piloto participar
printf '%s\n' '{"project_id":"estudio-1","skill":"cost","minutes":10,"tokens":200}' | LA_HORDA_KIT=hojas ./piloto participar
```

## Revisar una tarea / Preview a task

En un archivo privado `turno.json` fuera del proyecto, guarda esta cabecera en una sola línea. Sustituye `{}` por una entrada completa de `leaves`, usa la huella de tu perfil y elige un alias público. Para `request_id`, usa un UUID nuevo de 32 dígitos hexadecimales en minúsculas sin guiones. Ajusta los recursos que ofreces incluyendo el tiempo de conexión. Conserva la cabecera sin compartirla.

Save this one-line header in a private `turno.json` file outside the project. Replace `{}` with one complete `leaves` entry, use your profile fingerprint and choose a public alias. For `request_id`, use a fresh UUID as 32 lowercase hexadecimal digits without hyphens. Adjust your offered resources to include connection time. Keep the header private.

```json
{"leaf":{},"identity":"<huella/fingerprint>","alias":"<alias>","minutes":60,"tokens":200,"transport":"rest","request_id":"<uuid>"}
```

```sh
LA_HORDA_KIT=vista-hoja ./piloto participar < /ruta/privada/turno.json
```

Sustituye la ruta por la de tu archivo. La vista previa no reserva plaza. Lee la pregunta y los criterios de cierre antes de decidir si quieres reservar y entregar trabajo con `trabajar`.

Replace the path with your file’s path. The preview does not reserve a place. Read the question and completion criteria before deciding whether to reserve and submit work with `trabajar`.
