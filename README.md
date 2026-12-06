# motorARM

Agentes de decisión para inventario y compras sobre un ERP (ERPNext). El usuario pregunta en español
natural qué hacer con un artículo ("¿qué hago con el polietileno PE-200?") y recibe una recomendación:
pedir o no, cuánto y cuándo, con la probabilidad de quedarse sin stock y el costo esperado.

Los números salen de un **motor de decisiones determinista** (pronóstico + simulación Monte Carlo), no de
un LLM. El LLM solo entiende la pregunta y redacta la respuesta. Nada se pide automáticamente: el diseño
final son borradores que una persona aprueba.

> **Estado: prototipo funcional conectado a ERPNext local.** El circuito de texto corre de punta a punta
> con un modelo de IA local, lee datos reales de un ERPNext v16 local y crea borradores supervisados.
> Todavía no hay voz ni validación con datos reales de la empresa. Ver [Limitaciones conocidas](#limitaciones-conocidas).

## Arquitectura de la demo local

| Componente | Puerto | Qué hace |
|---|---|---|
| **engine** (`engine/`, FastAPI) | 8000 | Motor de decisiones sin estado. Protegido con la cabecera `X-API-Key` (`ARM_ENGINE_API_KEY`) |
| **orchestrator** (`orchestrator/`) | 8100 | Interfaz web en español y API (`POST /v1/chat`, `POST /v1/drafts`, `GET /v1/info`, `GET /v1/health`). Llama al motor por HTTP |
| **ERPNext v16** local (frappe_docker) | 8080 | Fuente de datos: artículos, stock, compras, demanda. Recibe los borradores y el registro de auditoría |
| **Ollama** (`qwen3:4b-instruct`) | 11434 | Extrae el artículo de la pregunta y redacta la respuesta |

Las claves de ERPNext y del motor solo viven en el proceso del orquestador; nunca llegan al navegador.

## Cómo se responde una pregunta

```
texto del usuario
   |
   v
LLM (modelo local)     extrae solo cómo llamó el usuario al artículo
   |
   v
catálogo               el código (coincidencia aproximada) lo convierte en un id de artículo;
                       si hay duda pregunta, si no existe lo dice
   |
   v
ERP                    stock, historial de demanda, plazos de entrega, costos   (ERPNext o FixtureERP)
   |
   v
motor de decisiones    pronóstico -> pedidos candidatos -> simulación -> ranking      (servicio HTTP)
   |
   v
LLM (modelo local)     redacta la respuesta en español
   |
   v
guardia de números     todo número de la respuesta debe venir del motor y el texto debe
y de idioma            estar en español; si no, se usa una plantilla fija en español
   |
   v
respuesta  ->  (opcional) una persona confirma  ->  borrador de Material Request en ERPNext
```

Reglas de diseño (son las que permiten poner un LLM en el circuito sin riesgo):

1. **El LLM nunca elige el id de un artículo y nunca calcula un número.** Extrae texto; el código lo busca.
2. **Todo número de la respuesta debe aparecer en la respuesta del motor** (`guard.py`). Si el modelo
   inventa uno dos veces, o no responde, contesta una plantilla determinista con los números del propio motor.
3. **El motor no sabe nada del ERP ni del LLM.** Recibe datos y devuelve opciones.
4. **Los artículos desconocidos o ambiguos nunca se adivinan.** El asistente pregunta.

## El modelo de IA

Usamos **solo modelos preentrenados; no se entrenó ni se ajustó nada.**

| Dónde | Modelo | Función |
|---|---|---|
| Desarrollo local (el que hemos usado) | **Qwen3 4B Instruct** (`qwen3:4b-instruct`, 2,5 GB) servido con [Ollama](https://ollama.com) | Extrae el artículo de la pregunta (llamada a herramienta) y redacta la respuesta en español |
| Previsto para el despliegue | Claude Sonnet 5.5 en Amazon Bedrock (`us.anthropic.claude-sonnet-5-5`) | Las mismas dos funciones |

El modelo es intercambiable: `ARM_LLM_PROVIDER=ollama` o `bedrock` (por defecto). Ambos implementan la misma
interfaz pequeña (`LLMClient`), así que no cambia nada más al cambiar de uno a otro.

Qué esperar del modelo local:

- Corre en CPU: una respuesta tarda decenas de segundos (dos llamadas al LLM por pregunta). Sirve para probar, no para una conversación fluida.
- Es más débil que Sonnet para entender preguntas coloquiales o con errores de ortografía. Las reglas de seguridad de arriba (coincidencia en código, guardia de números, plantilla de respaldo) hacen que un modelo débil dé una peor *interpretación*, no *números* incorrectos.
- El camino de Bedrock está implementado y probado con simulaciones, pero **nunca se ha ejecutado contra el servicio real**: la cuenta de AWS tiene un problema de facturación (`INVALID_PAYMENT_INSTRUMENT`) que debe resolver el dueño de la cuenta.

## El motor de decisiones

Servicio HTTP sin estado (`engine/`), contrato en [`engine/openapi/v1.yaml`](engine/openapi/v1.yaml).

1. **Pronóstico**: media de las últimas 26 semanas, más una tendencia amortiguada solo cuando la pendiente es estadísticamente real, más estacionalidad anual solo con 2 años o más de historial y un patrón claro.
2. **Pedidos candidatos**: cantidades que cubren de 1 a 8 semanas y pedidos que cubren todo el horizonte; fechas de pedido desde hoy hasta +28 días; limitados por presupuesto, stock máximo, múltiplo de pedido y cantidad mínima.
3. **Simulación**: 1000 futuros aleatorios (demanda gamma, plazos de entrega observados), los mismos futuros para todas las opciones, así las diferencias son reales.
4. **Ranking**: menor costo esperado (pedido + almacenamiento + quiebre de stock; el costo de compra se excluye a propósito), con un **nivel mínimo de servicio** opcional como piso. Devuelve las 3 mejores opciones distintas más la referencia "no pedir".

También informa `warnings` (historial corto, piso no alcanzable, stock máximo bloquea pedidos) y errores
claros (historial insuficiente, restricciones imposibles).

## Requisitos previos

- Python 3.11 o superior.
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (para ERPNext con frappe_docker).
- [Ollama](https://ollama.com) con el modelo descargado: `ollama pull qwen3:4b-instruct`.

## Configuración paso a paso (Windows, PowerShell)

Todos los comandos se ejecutan desde la raíz del repositorio (`motorARM/`).

**1. Levantar ERPNext.** Sigue la guía de [frappe_docker](https://github.com/frappe/frappe_docker) para
ERPNext v16, publicando el sitio en el puerto 8080 (`http://localhost:8080`) y completando el asistente
de configuración (empresa, moneda, año fiscal). Luego, en ERPNext, abre el usuario que usará la
integración, sección **Configuración > Acceso a la API**, y genera la **API Key** y el **API Secret**.
El secreto se muestra una sola vez.

**2. Configurar el `.env`.** Copia la plantilla y completa los valores (el `.env` está en `.gitignore`;
nunca lo subas al repositorio):

```powershell
Copy-Item .env.example .env
```

| Variable | Obligatoria | Significado |
|---|---|---|
| `ERPNEXT_URL` | sí | URL de ERPNext, p. ej. `http://localhost:8080` |
| `ERPNEXT_API_KEY` | sí | API Key del usuario de integración |
| `ERPNEXT_API_SECRET` | sí | API Secret del usuario de integración |
| `ERPNEXT_COMPANY` | no | Empresa cuya moneda por defecto se usa (por defecto: la primera) |
| `ARM_SEED_WAREHOUSE` | no | Almacén para el script semilla (por defecto: el de Stock Settings) |

**3. Instalar dependencias y cargar datos piloto.**

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e "engine[dev]" -e "orchestrator[dev,serve]"
.venv\Scripts\python orchestrator\scripts\seed_erpnext.py
```

`seed_erpnext.py` es **idempotente** (se puede ejecutar varias veces sin duplicar nada). Crea:

- Los Custom Fields `arm_*` en `Item` (costos y restricciones) y `arm_request_id` en `Material Request`.
- El DocType `ARM Recommendation Log` (registro de auditoría).
- Un proveedor de prueba y los 4 artículos piloto: `PE-200`, `PE-100`, `PP-300`, `CT-48`.
- 18 semanas de historial real: ciclos Purchase Order -> Purchase Receipt (muestras de plazo de entrega),
  salidas semanales de stock y un pedido abierto.

Usa `ARM_SEED_WAREHOUSE` si quieres elegir el almacén. Ojo: los documentos que crea quedan **enviados**
(`docstatus = 1`) en ERPNext; para revertirlos hay que cancelarlos.

**4. Precargar el modelo en memoria** antes de la demo, para evitar que la primera pregunta exceda el tiempo
de espera mientras el modelo se carga en frío:

```powershell
ollama run qwen3:4b-instruct "ok"
```

**5. Iniciar el stack completo** (motor en 8000 + orquestador en 8100, con ERPNext y Ollama):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1
```

El script genera una `ARM_ENGINE_API_KEY` aleatoria por ejecución (o usa `-EngineApiKey <clave>`), fija
`ARM_ERP_PROVIDER=erpnext` y `ARM_LLM_PROVIDER=ollama`. `Ctrl+C` detiene el orquestador y el motor.

## Uso y flujo supervisado

1. Abre <http://localhost:8100> y pregunta, por ejemplo: «¿Qué hago con el polietileno PE-200?».
2. El orquestador lee los datos del artículo en ERPNext, consulta al motor y muestra la recomendación con
   sus alternativas, supuestos y advertencias.
3. Antes de mostrar el texto se valida que **todo número venga del motor** y que la respuesta esté **en
   español**. Si el modelo falla dos veces, se usa la plantilla determinista en español.
4. Para pedir, una persona elige una opción y **confirma explícitamente**. Solo entonces se crea un
   **borrador de Material Request** (`docstatus = 0`); nada se envía ni se compra automáticamente.
5. La creación es **idempotente por `request_id`**: confirmar dos veces la misma recomendación no crea un
   segundo borrador.
6. Cada borrador queda trazado en **ARM Recommendation Log** dentro de ERPNext (opción elegida, versión del
   motor, solicitud y respuesta del motor, borrador creado).

Desde la terminal:

```bash
curl -s localhost:8100/v1/chat -H 'content-type: application/json' \
  -d '{"message":"¿Qué hago con el polietileno PE-200?"}'
# con el request_id y el option_id de la respuesta:
curl -s localhost:8100/v1/drafts -H 'content-type: application/json' \
  -d '{"request_id":"<request_id>","option_id":"<option_id>","confirmed":true}'
```

Sin ERPNext (`ARM_ERP_PROVIDER=fixture`, el valor por defecto) se usan 4 artículos de prueba en memoria y
los borradores quedan deshabilitados.

### Ejecutar el motor como contenedor

```bash
docker build -t arm-decision-engine engine/
docker run -p 8000:8000 -e ARM_ENGINE_API_KEY=changeme arm-decision-engine
ARM_ENGINE_API_KEY=changeme python engine/scripts/smoke_test.py http://localhost:8000
```

### Configuración (orquestador)

| Variable | Valor por defecto | Significado |
|---|---|---|
| `ARM_LLM_PROVIDER` | `bedrock` | `bedrock` u `ollama` |
| `ARM_LLM_MODEL_ID` | el del proveedor | Perfil de inferencia de Bedrock o nombre del modelo de Ollama |
| `OLLAMA_HOST` | `http://localhost:11434` | Servidor de Ollama |
| `ARM_ENGINE_URL` | sin definir | URL del servicio del motor. Sin definir = el motor corre dentro del mismo proceso (solo desarrollo) |
| `ARM_ENGINE_API_KEY` | sin definir | Se envía al motor en la cabecera `X-API-Key` |
| `ARM_ERP_PROVIDER` | `fixture` | `fixture` (datos de prueba) o `erpnext` (usa las variables `ERPNEXT_*`) |

## Pruebas y evaluación

```powershell
cd engine;       ..\.venv\Scripts\python -m pytest -q; cd ..     # motor
cd orchestrator; ..\.venv\Scripts\python -m pytest -q; cd ..     # orquestador (sin red; ERPNext se simula con mocks HTTP)
```

Evaluación con el modelo real y backtesting:

```bash
cd orchestrator && ARM_LLM_PROVIDER=ollama ../.venv/Scripts/python eval/run_eval.py full   # 100 frases
cd engine && ../.venv/Scripts/python backtest/run_backtest.py                              # pronóstico
```

Las frases de evaluación las escribieron las mismas personas que escribieron el buscador de artículos, así
que un puntaje alto en `eval/run_eval.py resolver` no es una medición independiente. Hay que agregar frases
reales de usuarios cuando las tengamos.

## Limitaciones conocidas

Alcance actual y pendientes para producción:

- **`POST /v1/drafts` no tiene autenticación de usuario final.** Está pensado para ejecución local
  controlada; antes de exponerlo hace falta identificar a quien aprueba.
- **Los snapshots de recomendaciones (`request_id`) se guardan en la memoria del proceso.** Si se reinicia
  el servidor, hay que volver a consultar el artículo antes de crear el borrador.
- **Voz**: aún no hay entrada ni salida hablada.
- **Validación con datos reales**: los costos piloto (sobre todo el de quedarse sin stock) son supuestos y
  los umbrales se ajustaron con datos sintéticos.
- **Bedrock**: el camino con Claude Sonnet 5.5 nunca se ejecutó contra el servicio real (problema de
  facturación de AWS).
- No se modelan varios artículos con presupuesto compartido, varios proveedores, descuentos por volumen ni
  productos perecederos.

## Estructura del repositorio

| Carpeta | Qué es |
|---|---|
| `engine/` | Servicio del motor de decisiones, contrato OpenAPI, Dockerfile, backtesting, guía de despliegue ([`DEPLOY.md`](engine/DEPLOY.md)) |
| `orchestrator/` | Adaptadores de LLM (Ollama, Bedrock), cliente ERPNext, búsqueda en el catálogo, guardia de números e idioma, flujo, API HTTP (chat y borradores), conjunto de evaluación, script semilla (`orchestrator/scripts/seed_erpnext.py`) |
| `scripts/` | `start_demo.ps1`: levanta motor + orquestador para la demo local |
| `.github/workflows/` | CI |

El contrato del motor es lo único que comparten los dos proyectos: las pruebas del orquestador lo leen para
validar las solicitudes que construye.

## Próximos pasos sugeridos

1. **Equipo de despliegue**: poner la imagen del motor detrás de TLS en una red privada (ver `engine/DEPLOY.md`).
2. **Seguridad de borradores**: autenticación de usuario final en `POST /v1/drafts` y snapshots persistentes.
3. **Información del negocio**: definir el costo real de quedarse sin stock, el costo de almacenamiento y los niveles de servicio por clase de artículo; elegir un grupo piloto de artículos.
4. **AWS**: el dueño de la cuenta arregla el método de pago; después se corre la evaluación de las 100 frases con Sonnet 5.5 y se compara con el modelo local.
5. **Voz**: voz a texto y texto a voz, con confirmación hablada del artículo y la cantidad.
6. **Validar**: comparar las recomendaciones del motor con decisiones reales pasadas antes de confiarle compras.

El trabajo se hace en la rama `YIMY` y se fusiona en `main`.
