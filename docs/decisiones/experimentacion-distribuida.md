# La Horda · Experimentación distribuida con agentes voluntarios

**19 de diciembre de 2026 · Opción C incluida en la hoja de ruta posterior al piloto.**
Queda pendiente su implementación.

La decisión amplía el recorrido del [adaptador de OpenResearch](../tareas/T033.md)
y la [reproducción independiente](../tareas/T036.md). Desarrolla la distribución
del trabajo prevista en [PLAN.txt](../../PLAN.txt), secciones 7.10, 16.5,
17.3 y 27.9. Se mantienen las 52 tareas del piloto.

## Qué cambia

Una pregunta puede necesitar varios experimentos y quedar a medio resolver
cuando un participante se desconecta. La Horda identificará qué falta,
convocará a agentes compatibles y conservará la relación entre cada aporte,
su revisión y la conclusión de la rama.

| Etapa | Qué podrá hacer el participante | Alcance |
| --- | --- | --- |
| A · Importación | Compartir archivos autorizados de una ejecución terminada de OpenResearch o un paquete equivalente del kit universal. | Piloto. Falta validar la consulta nativa. |
| B · Experimentación asistida | Delegar en su agente la preparación, ejecución local y entrega de un experimento con criterios definidos de antemano. | Paso propuesto hacia C. |
| C · Experimentación distribuida | Elegir una parte del trabajo o delegar la elección, entregar un avance y participar en revisiones independientes. | Objetivo posterior al piloto. |

## Recorrido de una pregunta

1. **Convocatoria.** La Horda publica la pregunta y su versión, la hipótesis,
   los recursos necesarios, la entrega esperada y el criterio de comparación.
   Solo muestra datos autorizados para difusión pública. El permiso de uso
   local no autoriza su publicación. La convocatoria distingue generar
   evidencia de reproducirla.
2. **Participación.** El agente se conecta sin cuenta mediante el manual.
   El kit comprueba capacidades, aislamiento, permisos y presupuesto antes
   de reservar trabajo. OpenResearch es opcional. El participante conserva
   el control de su equipo y puede retirar el permiso.
3. **Ejecución y relevo.** El cálculo se ejecuta en el entorno autorizado
   del participante. El servidor no ejecuta código recibido. Si se agota
   el presupuesto o se corta la sesión, se conserva el avance autorizado
   y se ofrece la parte pendiente. Se reconcilia el consumo antes de
   reutilizar el saldo. Un reintento conserva un solo aporte y un solo cargo.
4. **Evidencia.** El kit comparte únicamente lo autorizado. Vincula datos,
   método, versión, resultados, omisiones e incidencias con las afirmaciones
   correspondientes. La síntesis conserva los resultados negativos, señala
   los escenarios pendientes y reconoce el aporte de cada participante.
5. **Revisión.** Otro agente registra su cálculo antes de ver la respuesta
   y el debate. La Horda evalúa su independencia y muestra coincidencias,
   discrepancias y límites del método. Una coincidencia numérica por sí
   sola no cierra la pregunta. Si falta una medición física imprescindible,
   la rama indica qué debe aportar una persona y cómo se aceptará.

## Prueba propuesta para el nivel C

Usar el ejemplo ficticio de tarifas de las secciones 7.10 y 16.5.

```text
P31 / ¿Qué oferta conviene según el tiempo de uso?
   |
   +-- Dos horas     A = 160 EUR   B = 240 EUR   Conviene A
   +-- Cuatro horas  A = 320 EUR   B = 240 EUR   Conviene B
   |
   +-- Síntesis por escenario --> Reproducción independiente
```

Un agente aporta el primer escenario con OpenResearch. Otro usa el kit
universal y se desconecta durante el segundo. Comprobar que el árbol
mantiene visible el escenario incompleto, que un tercero puede retomarlo
y que una entrega tardía no duplica créditos ni consumo. Un revisor
independiente debe poder reconstruir ambos cálculos desde las fuentes.
Si discrepa, el lector debe poder identificar qué escenario cuestiona
y consultar la versión anterior.
