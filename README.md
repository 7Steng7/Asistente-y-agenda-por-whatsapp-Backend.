# Atiende: API y asistente

Atiende es un asistente de WhatsApp para negocios de servicios, como clínicas, veterinarias, centros de estética o talleres. Responde con la información del negocio, agenda citas con disponibilidad real y pasa la conversación a una persona cuando hace falta.

Este repositorio es el **backend**: la API que usa el panel, la integración con WhatsApp y el asistente con Claude. El panel web está en el [repositorio del frontend](https://github.com/7Steng7/Asistente-y-agenda-por-whatsapp-Frontend.).

> Las imágenes muestran un negocio ficticio, "Clínica Dental Ejemplo", con datos de prueba.

![El panel atendiendo conversaciones sobre esta API](docs/screenshots/conversaciones.png)

## Qué resuelve

Los negocios de servicios responden las mismas preguntas todo el día por WhatsApp, pierden clientes fuera de horario y agendan a mano. Atiende se configura por negocio, sin código distinto por tipo de negocio, y en una sola instalación atiende a varios negocios con sus datos siempre separados.

## Qué hace

- **Responde con la información del negocio:** servicios, precios, horarios, preguntas frecuentes y una base de conocimiento con búsqueda semántica (RAG). Si no encuentra la respuesta, lo dice y pasa la conversación a una persona en lugar de inventar.
- **Agenda, mueve y cancela citas** con disponibilidad real, según el horario, la duración de cada servicio y las reglas del negocio.
- **Pasa la conversación a una persona** cuando el cliente lo pide, cuando no sabe la respuesta o cuando detecta un intento de manipulación. Una persona del equipo la toma desde el panel y luego la devuelve al asistente.
- **Mantiene el panel en tiempo real** por WebSocket: mensajes nuevos, estado de entrega en WhatsApp, cambios en las citas y avisos de consumo.
- **Controla el gasto de IA:** registra tokens y costo de cada respuesta, avisa al 80 % del presupuesto mensual y al 100 % deja de llamar al modelo y pasa las conversaciones al equipo.
- **Equipo con roles:** dueño y recepción, invitaciones por enlace y permisos verificados en cada endpoint.
- **Aprende de lo que no supo:** las preguntas sin respuesta se convierten en sugerencias para que el negocio agregue la respuesta.
- **Simulador:** un chat que recorre el mismo camino que un mensaje de WhatsApp, para probar y hacer demos sin conectar un número.

![Simulador con la traza de lo que hizo el asistente](docs/screenshots/simulador.png)

## Cómo funciona

```mermaid
flowchart LR
    C[Cliente en WhatsApp] -->|webhook firmado| API
    P[Panel web] <-->|HTTPS + cookie de sesión| API
    P <-->|WebSocket| API
    API[API FastAPI] --> DB[(MongoDB Atlas<br/>datos + Vector Search)]
    API -->|tareas| R[(Redis)]
    R --> W[Worker]
    W -->|respuestas| Claude[Claude]
    W -->|embeddings| V[Voyage AI]
    W -->|mensajes| WA[WhatsApp Cloud API]
    W --> DB
    W -->|eventos| R
    R -->|pub/sub| API
```

1. El mensaje del cliente llega por un webhook cuya firma se verifica. La API lo guarda y encola la respuesta.
2. El worker arma el contexto (instrucciones, datos del negocio, citas del cliente) y conversa con Claude en un bucle de herramientas controlado por el código.
3. La respuesta se guarda con su traza, se envía a WhatsApp y el panel la recibe al instante.

## El asistente: la IA propone, el código decide

- **Modelos:** Claude Haiku por defecto. Si no termina en 5 pasos, se reintenta una vez con Claude Sonnet, y si tampoco termina, pasa a una persona. El costo por respuesta queda acotado.
- **Citas seguras:** el modelo solo propone (agendar, mover, cancelar). El código valida la disponibilidad, exige que el cliente haya respondido después de la propuesta y vuelve a revisar el horario al confirmar. Cada cita ocupa bloques de 15 minutos con un índice único, así que dos reservas simultáneas no pueden quedarse con el mismo horario.
- **Instrucciones separadas de los datos:** los mensajes del cliente nunca se mezclan con las instrucciones del sistema. Los intentos de manipulación se registran y, si se repiten, la conversación pasa a una persona.
- **Trazabilidad:** cada respuesta guarda el modelo, los pasos, las herramientas usadas, las fuentes consultadas, los tokens y el costo.
- **Límites:** máximo de respuestas por contacto por hora y tope mensual de gasto por negocio.
- **Evaluaciones:** un conjunto de pruebas corre contra el modelo real antes de cambiar las instrucciones del asistente.

## La API

36 endpoints REST bajo `/api/v1`, más el WebSocket del panel, documentados con OpenAPI en `/api/docs`. Los errores siguen el formato RFC 9457, con mensajes en español y el detalle de cada campo inválido.

![Documentación interactiva de la API](docs/screenshots/api-docs.png)

| Módulo | Qué cubre |
| --- | --- |
| `auth` | Inicio de sesión, sesión, cierre e invitaciones |
| `conversations` | Conversaciones, mensajes, tomar, devolver y cerrar |
| `companies` | Configuración del negocio, preguntas frecuentes, sugerencias y equipo |
| `appointments` | Disponibilidad y citas |
| `knowledge` | Base de conocimiento: fragmentos, embeddings y búsqueda vectorial |
| `assistant` | Bucle con Claude, herramientas, guardas y traza |
| `whatsapp` | Webhook, envío de mensajes, estados de entrega y simulador |
| `usage` | Registro de consumo de IA y tope mensual |

## Seguridad y datos personales

- **Aislamiento entre negocios:** ninguna consulta a la base se hace sin el filtro del negocio, y cada módulo tiene pruebas que lo verifican.
- **Sesiones:** la sesión se guarda en el servidor y viaja en una cookie `HttpOnly`, así que puede cerrarse al instante. Las peticiones que cambian datos solo se aceptan desde orígenes permitidos.
- **Contraseñas:** siguen la guía NIST SP 800-63B y se guardan con Argon2id y pepper.
- **WhatsApp:** cada webhook se verifica con la firma de Meta.
- **Datos personales:** retención configurable (90 días por defecto), con borrado automático, y aviso de privacidad antes de la primera respuesta, según la Ley 1581 de 2012 de Colombia.
- **Secretos:** solo en variables de entorno, nunca en el repositorio ni en los logs.

## Tecnología

- **Python 3.13 y FastAPI**, organizado como monolito modular.
- **MongoDB Atlas** con Beanie (Pydantic) y Atlas Vector Search para la búsqueda semántica.
- **Redis** para la cola de tareas (`saq`) y para publicar eventos al panel.
- **Claude** (Anthropic) para el asistente y **Voyage AI** para los embeddings.
- **pytest** con una base MongoDB real en contenedores (Testcontainers), y **Ruff** para estilo.

## Calidad

- Desarrollo guiado por pruebas en los services: más de 200 pruebas unitarias y de integración contra MongoDB real.
- Pruebas específicas de aislamiento entre negocios, autorización por rol e inyección de prompts.
- Cada decisión técnica está documentada en un registro de decisiones (ADR), con el contexto y las alternativas que se descartaron.

## Correrlo en local

Requiere Python 3.13, [`uv`](https://docs.astral.sh/uv/) y Docker.

```bash
uv sync
cp .env.example .env          # y genera SESSION_SECRET y PASSWORD_PEPPER como indica el archivo
docker compose up -d          # MongoDB Atlas local y Redis
uv run python -m app.scripts.create_owner   # crea un negocio y su dueño
```

Luego, en dos terminales:

```bash
uv run uvicorn app.main:create_app --factory --reload   # API en http://localhost:8000
uv run saq app.workers.main.settings                    # worker
```

Sin claves de WhatsApp se trabaja con el simulador. Sin clave de Anthropic, el asistente pasa todas las conversaciones a una persona.

| Comando | Qué hace |
| --- | --- |
| `uv run pytest` | Pruebas (las de integración levantan MongoDB en Docker) |
| `uv run ruff check .` · `uv run ruff format .` | Estilo |

## Estado

MVP funcional, en preparación para un piloto con un negocio real. Fuera del alcance del MVP: recordatorios automáticos, pagos, varios números por negocio y campañas.
