# PoS Agent Memory

**Un agente de IA que recuerda dónde se detuvo, pide permiso antes de actuar y nunca repite una operación terminada después de un reinicio.**

PoS Agent Memory es una pequeña biblioteca de Python que une una memoria operativa duradera (SQLite, estado firmado con Ed25519, diario de decisiones encadenado por hashes) con una puerta de autorización.

| Paso | Qué ocurre | Respuesta |
|---|---|---|
| PLAN | operación registrada como pendiente | `PENDING` / `WAIT` |
| SIN GRANT | ejecución sin grant firmado del operador | `REJECT` |
| GRANT FIRMADO | grant ligado exactamente a esta operación | `ACT_NOW`, efecto una sola vez, `DONE` |
| REINICIO | memoria reabierta desde el disco | `DONE` |
| REINICIO + REPETICIÓN | la misma petición otra vez | `SILENCE`, sin segundo efecto |
| ROLLBACK LOCAL CONJUNTO | base de datos y testigo local restaurados juntos | `BLOCKED` por el testigo externo |

> AI proposes. Humans approve. No Proof, No Action.

## Inicio rápido

```bash
python -m pip install -e ".[dev]"
python -m pos_agent_memory demo
python -m pytest -q
```

La demo termina con `EFFECTS: 1`.

## Puerta de autorización

La `ReferenceGate` incluida es solo para pruebas y la demo; **no es** Proof-of-Silence. El motor Proof-of-Silence es privado y comercial, disponible en [neonai.shop](https://neonai.shop), y no forma parte de este repositorio. El plugin cliente público **PoS Connect** (Apache-2.0) está en [github.com/Jerryolo/pos-connect](https://github.com/Jerryolo/pos-connect).

## Conectar un agente

Desde la versión 0.3.2 el host puede crear un despliegue y responder a las peticiones JSON del agente desde la línea de comandos. Cada llamada a `call` es un proceso nuevo que vuelve a abrir la memoria desde el disco.

```bash
python -m pos_agent_memory init ./deploy my-chain-id
python -m pos_agent_memory serve-witness ./deploy
echo '{"op":"status","id":"order-0001"}' | python -m pos_agent_memory call ./deploy
python -m pos_agent_memory grant ./deploy grant-0001 order-0001 "Synthetic local note" "Owner approved exact synthetic note" -
```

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

Software LAB. **PRODUCTION: NO-GO.** **PERFORMANCE TARGET 2x: FAIL.** **PHYSICAL WITNESS: NOT_TESTED.** Estado de revisión: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet. Si la base de datos, el testigo local y el testigo externo se revierten juntos, el rollback no se detecta, y si además se borró el archivo del efecto sintético, la misma operación puede ejecutarse otra vez. Sin el testigo externo basta con revertir juntos la base de datos y el testigo local. Quien tenga la clave de firma STATE puede reescribir el estado firmado. La frescura del grant depende del reloj local. Este repositorio no incluye anclaje temporal.

Pruebas: 174/174 en Linux (Python 3.10-3.13), versión 0.3.2. Ejecución de laboratorio de Jerzy en ASUS con Windows 11 y v0.2.3: 113/113.

Licencia Apache-2.0, Copyright 2026 Jerzy Skiba.

[English](README.md) · [Polski](README_PL.md)
