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

## Estado y limitaciones

Software LAB. **PRODUCTION: NO-GO.** **PERFORMANCE TARGET 2x: FAIL.** **PHYSICAL WITNESS: NOT_TESTED.** Estado de revisión: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet. Si la base de datos, el testigo local y el testigo externo se revierten juntos, el rollback no se detecta, y si además se borró el archivo del efecto sintético, la misma operación puede ejecutarse otra vez. Sin el testigo externo basta con revertir juntos la base de datos y el testigo local. Quien tenga la clave de firma STATE puede reescribir el estado firmado. La frescura del grant depende del reloj local. Este repositorio no incluye anclaje temporal.

Pruebas: 141/141 en Linux (Python 3.10-3.13). Ejecución de laboratorio de Jerzy en ASUS con Windows 11 y v0.2.3: 113/113.

Licencia Apache-2.0, Copyright 2026 Jerzy Skiba.

[English](README.md) · [Polski](README_PL.md)
