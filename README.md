# cierzo

Lee los partidos de LaLiga en ESPN y los guarda en una base de datos de Supabase. Solo necesita Python 3.12, sin instalar nada más.

| Tarea | Qué trae | Horario |
|---|---|---|
| `previas` | Últimos cinco resultados y último once de cada equipo, y las plantillas | Una vez al día, por la mañana |
| `onces` | Los onces de los partidos que empiezan en menos de 100 minutos | Cada 10 minutos en horas de partido |
| `resultados` | Sigue los partidos en juego, con una lectura cada 45 segundos, hasta que acaba el último | De reserva, sin horario |
| `calendario` | Todos los partidos de la temporada, por si cambian de hora | De reserva, sin horario |

Las dos de reserva solo hacen falta si la base de datos deja de leer los marcadores por su cuenta.

Si no hay nada que leer, cada tarea acaba en unos segundos.

## Cambiar los horarios

Los horarios están en [cron-job.org](https://console.cron-job.org/jobs), con una entrada por tarea. No están en el workflow porque los `schedule` de GitHub se retrasan o se pierden, y porque GitHub los apaga en los repositorios públicos que pasan 60 días sin cambios.

Cada entrada llama a GitHub así:

| Campo | Valor |
|---|---|
| URL | `https://api.github.com/repos/19lybhs/cierzo/actions/workflows/leer.yml/dispatches` |
| Método | `POST` |
| Cabecera `Accept` | `application/vnd.github+json` |
| Cabecera `Authorization` | `Bearer ` y un token de GitHub con permiso «Actions: read and write» solo en este repositorio |
| Cuerpo | `{"ref":"main","inputs":{"tarea":"onces"}}` |
| Zona horaria | Europe/Madrid |

También se puede lanzar a mano en Actions > Leer > Run workflow, con la opción de leer sin guardar nada.

## Claves

En Settings > Secrets and variables > Actions: `SUPABASE_URL` y `SUPABASE_SECRET_KEY`. Los registros de un repositorio público los puede leer cualquiera, así que el código nunca escribe ni la dirección ni la clave.

## Probar

```bash
python3 -m unittest
SUPABASE_URL=... SUPABASE_SECRET_KEY=... python3 -m cierzo previas --simular
```

## Qué guarda

- `match_previews.teams`: `{"<id del equipo>": {"confirmed", "previous", "recent"}}`. Un dato que ESPN deja de dar se conserva.
- `players`: identificador de ESPN y nombre.
- Los marcadores pasan por la función `ingest_matches`, que decide qué cambia. ESPN no tiene una API documentada: si cambia el formato, la ejecución sale en rojo y no se toca lo que ya había.
