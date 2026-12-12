# Atiende: API

Atiende es un asistente de WhatsApp para negocios de servicios, como clínicas, veterinarias, centros de estética o talleres. Responde con la información del negocio, agenda citas y pasa la conversación a una persona cuando hace falta.

Esta es la API que usan el asistente y el panel web.

## Qué hace hoy

- Inicio de sesión del equipo de cada negocio, con roles de dueño y recepción.
- Varios negocios en una sola instalación, con sus datos siempre separados.

**En desarrollo:** conversaciones en tiempo real, integración con WhatsApp, respuestas con la información del negocio, agenda de citas y control del consumo de IA.

## Tecnología

Python con FastAPI y MongoDB Atlas (Beanie), más Redis para tareas en segundo plano. Se prueba con pytest contra una base MongoDB real en contenedores.

La sesión se guarda en el servidor y puede cerrarse al instante. Las contraseñas siguen el estándar NIST actual y se guardan con Argon2id. Ninguna consulta a la base se hace sin el filtro del negocio.
