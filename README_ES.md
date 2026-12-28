# PoS Agent Memory

**Versión LAB 0.3.5. Una biblioteca de Python que registra dónde se detuvo un agente de IA, espera un grant firmado del operador antes de actuar y, tras un reinicio, devuelve el resultado guardado en lugar de repetir una operación terminada, dentro de los límites de [Estado y limitaciones](#estado-y-limitaciones).**

PoS Agent Memory es una pequeña biblioteca de Python que une una memoria operativa duradera (SQLite, estado firmado con Ed25519, diario de decisiones encadenado por hashes) con una puerta de autorización. La aplicación anfitriona debe llamarla antes de ejecutar una operación; no es un agente independiente y por sí sola no hace nada. Está pensada para desarrolladores que crean agentes de IA que realizan acciones y quieren que esas acciones esperen el grant firmado de un operador humano y no se ejecuten dos veces tras un reinicio. «Memoria» significa aquí el estado registrado de las operaciones (dónde se detuvo una operación y si ya se ejecutó, es decir, idempotencia), no la generación aumentada por recuperación (RAG), los embeddings ni la memoria vectorial.

La biblioteca solo controla las operaciones que la aplicación canaliza a través de ella. Por sí sola no detiene nada; las acciones realizadas fuera de ella no se registran ni se bloquean.

| Paso | Qué ocurre | Respuesta |
|---|---|---|
| PLAN | operación registrada como pendiente | `PENDING` / `WAIT` |
| SIN GRANT | ejecución sin grant firmado del operador | `REJECT` |
| GRANT FIRMADO | grant ligado exactamente a esta operación | `ACT_NOW`, efecto una sola vez, `DONE` |
| REINICIO | memoria reabierta desde el disco | `DONE` |
| REINICIO + REPETICIÓN | la misma petición otra vez | `SILENCE`, sin segundo efecto |
| ROLLBACK LOCAL CONJUNTO | base de datos y testigo local restaurados juntos | `BLOCKED` por el testigo externo |

> AI proposes. Humans approve. No Proof, No Action.

*Proof-of-Silence™ Agent Memory, versión LAB 0.3.5. Proyecto: [neonai.shop](https://neonai.shop).*

Comparación de este repositorio LAB con PoS Standard: [LAB (este repositorio) vs PoS Standard](#lab-este-repositorio-vs-pos-standard).

## Inicio rápido

Requiere Python 3.10+ y `cryptography`. El paquete no está en PyPI; se instala desde el ZIP descomprimido o un clon del repositorio. Crea primero un entorno virtual, como en [README.md](README.md#quickstart).

```bash
python -m pip install -e ".[dev]"
python -m pos_agent_memory demo
python -m pytest -q
```

La demo termina con `EFFECTS: 1`.

## Cómo funciona

```mermaid
stateDiagram-v2
    [*] --> UNKNOWN
    UNKNOWN --> PENDING: plan
    PENDING --> PENDING: sin grant o grant incorrecto / REJECT
    PENDING --> IN_FLIGHT: puerta ACT_NOW, reserva guardada antes del efecto
    IN_FLIGHT --> DONE: efecto escrito y verificado
    IN_FLIGHT --> IN_FLIGHT: fallo o repetición / WAIT, revisión manual
    DONE --> DONE: repetición tras reinicio / SILENCE
    IN_FLIGHT --> BLOCKED: discrepancia de estado, firma, diario o testigo
    DONE --> BLOCKED: discrepancia de estado, firma, diario o testigo
    BLOCKED --> [*]: revisión humana
```

## Puerta de autorización

La `ReferenceGate` incluida es solo para pruebas y la demo; **no es** Proof-of-Silence. El motor Proof-of-Silence es privado y comercial, disponible en [neonai.shop](https://neonai.shop), y no forma parte de este repositorio. El plugin cliente público **PoS Connect** (Apache-2.0) está en [github.com/Jerryolo/pos-connect](https://github.com/Jerryolo/pos-connect).

Dos nombres de las respuestas vienen de la historia del proyecto. `pos_verdict` es el veredicto devuelto por la puerta conectada; en este repositorio y en la demo es la `ReferenceGate` incluida (solo para pruebas y la demo, no es Proof-of-Silence). Proof-of-Silence es una puerta externa opcional que no se incluye aquí y se conectaría mediante la interfaz `Gate`. `hgi-agent-native-1` es el nombre del formato de la API JSON, que se mantiene sin cambios para que los clientes existentes sigan funcionando.

## Conectar un agente

Desde la versión 0.3.2 el host puede crear un despliegue y responder a las peticiones JSON del agente desde la línea de comandos. Cada llamada a `call` es un proceso nuevo que vuelve a abrir la memoria desde el disco.

```bash
python -m pos_agent_memory init ./deploy my-chain-id
python -m pos_agent_memory serve-witness ./deploy
echo '{"op":"status","id":"order-0001"}' | python -m pos_agent_memory call ./deploy
python -m pos_agent_memory grant ./deploy grant-0001 order-0001 "Synthetic local note" "Owner approved exact synthetic note" -
```

`serve-witness` se ejecuta en primer plano y no termina solo, así que necesita una segunda terminal (o un servicio en segundo plano). Déjalo en marcha mientras envías peticiones desde la primera terminal; si se detiene, las peticiones responden `BLOCKED` con `EXTERNAL_WITNESS_UNAVAILABLE`.

Desde Python, `pos_agent_memory.call(deployment, raw_json)` hace lo mismo. `open_native(deployment)` devuelve una `NativeMemory` abierta o una respuesta JSON BLOCKED con un código `reason` si la memoria no se puede abrir o verificar (estado dañado, archivo ausente, testigo caído), en lugar de un traceback.

Reglas:

* `grant` debe ser una **cadena** JSON, exactamente como la devolvió el comando `grant`. Un grant enviado como objeto da `REJECT` con `INVALID_GRANT_FORMAT`.
* `received_at` debe ser igual al `issued_at` del grant y llevar zona horaria. Poner la hora actual da `REJECT` con `EVIDENCE_TIME_MISMATCH`.
* Las respuestas `execute` incluyen `state` y `next_action`. `INVALID_REQUEST` y `BLOCKED` incluyen un código `reason` corto, sin rutas, claves ni valores guardados.
* Para `IN_FLIGHT`, `status` e `inspect` responden `next_action: MANUAL_RECONCILIATION`.
* `authorises_execution` es siempre `false` a propósito: la respuesta describe lo que ya ocurrió y no es un permiso que el agente pueda guardar y presentar después. El campo se mantiene por compatibilidad.
* El directorio de efectos y la clave del operador deben ser inaccesibles para el proceso del agente. Ejecuta el agente como un usuario del sistema separado, en un contenedor o en un sandbox que solo pueda pasar peticiones JSON al host. De lo contrario, el agente puede escribir un archivo de efecto sin pasar por la puerta o leer la clave del operador y firmar su propio grant.

Ejemplos completos de peticiones y respuestas: [README.md](README.md#connecting-an-agent).

## Estado y limitaciones

Software LAB. **PRODUCTION: NO-GO.** **PERFORMANCE TARGET 2x: FAIL.** **PHYSICAL WITNESS: NOT_TESTED.** Estado de revisión: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet. Si la base de datos, el testigo local y el testigo externo se revierten juntos, el rollback no se detecta, y si además se borró el archivo del efecto sintético, la misma operación puede ejecutarse otra vez. Sin el testigo externo basta con revertir juntos la base de datos y el testigo local. Quien tenga la clave de firma STATE puede reescribir el estado firmado. La frescura del grant depende del reloj local.

* La biblioteca solo controla las operaciones que la aplicación canaliza a través de ella. Por sí sola no detiene nada; las acciones realizadas fuera de ella no se registran ni se bloquean.
* Datos personales: la biblioteca no tiene un comando para borrar una sola operación. Las notas y evidencias se guardan en texto plano en el estado firmado, el identificador de la operación también se escribe en el diario de decisiones firmado y encadenado por hashes, el texto de la nota se escribe en el archivo del efecto, y un grant del operador usado se guarda con sus límites, que contienen la misma nota y evidencia. Borrar una entrada a mano rompería las firmas y la cadena de hashes, y la memoria se bloquearía. No guardes datos personales en notas, evidencias ni identificadores; usa identificadores sintéticos o seudónimos. Si aun así guardas allí datos personales, tú (el operador) eres el responsable del tratamiento y respondes de la base jurídica, la conservación y la supresión conforme al RGPD.
* El contenido guardado no se comprueba: la biblioteca registra lo que recibe y no juzga si una nota o evidencia guardada es verdadera o segura. Trata el contenido guardado como entrada no confiable (envenenamiento de la memoria, prompt injection mediante texto guardado).
* No está pensada para usos críticos para la seguridad sin una revisión independiente.
* El único efecto es un archivo de nota local sintético y desechable. No se incluyen pagos reales, herramientas externas ni integración con agentes.
* No cubre: transporte remoto del testigo por TLS, aplicación a nivel del sistema operativo, conciliación de efectos secundarios externos, rotación de claves.
* El estado firmado guarda rutas absolutas, por lo que un despliegue no se puede simplemente mover.
* La verificación vuelve a leer todo el diario en cada transacción; el coste crece con el historial.
* Este repositorio no incluye anclaje temporal.

## Resultados de las pruebas

| Ejecución | Entorno | Resultado |
|---|---|---|
| v0.2.3 | Ejecución de laboratorio del autor en Windows 11 (portátil ASUS), con el motor privado PoS 1.1.2 | 113/113 |
| v0.3.5 (este repositorio) | Linux, Python 3.10-3.13, puerta de referencia | 196/196 |
| v0.3.4 | Linux, Python 3.10-3.13, puerta de referencia | 186/186 |
| v0.3.3 | Linux, Python 3.10-3.13, puerta de referencia | 182/182 |
| v0.3.2 | Linux, Python 3.10-3.13, puerta de referencia | 174/174 |

## LAB (este repositorio) vs PoS Standard

| | LAB (este repositorio) | PoS Standard |
|---|---|---|
| Licencia | Apache-2.0 | Licencia comercial: uso en tu propia organización, incluido el uso en producción; sin redistribución. El archivo LICENSE de la descarga es el texto vinculante. |
| Puerta | `ReferenceGate` incluida, solo para pruebas y la demo; no es Proof-of-Silence | Proof-of-Silence v1.1.3: puerta de acciones en Python descargable y verificador offline |
| Soporte | Ninguno; se ofrece «TAL CUAL», sin garantías | Según las condiciones de la tienda |
| Estado | LAB; producción NO-GO | Como se describe en la página de la tienda: para tus propios agentes de IA y sistemas internos, incluido el uso en producción en tu organización |

Versión de producción: PoS Standard €49 en https://neonai.shop

## Licencia

Licencia Apache-2.0, Copyright 2026 Jerzy Skiba. Véase [LICENSE](LICENSE) y [NOTICE](NOTICE).

Se ofrece bajo Apache-2.0 «TAL CUAL», sin garantías; véase LICENSE.

[English](README.md) · [Polski](README_PL.md)
