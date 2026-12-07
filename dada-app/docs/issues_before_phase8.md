# Phase 8 App implementation issues

Issues are implementation stages to resolve and verify when Phase 8 implementation begins; they do not block its start. Phase 8 decisions and the start gate are maintained in the canonical [Phase 8 decision record](../../dada-api/docs/phases/phase_8.md).

Record each resolution with its root cause, affected surface, remediation, verification, owner, and completion date.

| ID | Issue | Required documented outcome | Status |
| --- | --- | --- | --- |
| `I8-01` | Object list per image not scrolling | The user should be able to scroll down the object list of an image | **RESOLVED** |
| `I7-02` | Annotation settings: class strategy availability | Present concise, actionable availability guidance without internal IDs or raw evidence diagnostics | **RESOLVED** |
| `I7-03` | `dada-api` quote-named directory replication | Identify and remove the configuration/command path that creates the spurious directory hierarchy; verify `make infra-up` no longer creates it | **RESOLVED** |
| `I7-04` | `dada-app` image position in annotation canvas | images should be displayed in the center of the canvas | **RESOLVED** |
| `I7-05` | `dada-app` Unauthorized requests | If user session has expired or anauthorized responses arrive, go to login | **RESOLVED** |

## I8-01

The right side panel that displays objects in an image should be scrollable to let the users see all objects annotated in
that image.

**Resolution record**: fixed as a side effect of issue I7-04.

