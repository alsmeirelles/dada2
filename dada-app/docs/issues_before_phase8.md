# Phase 8 App implementation issues

Issues are implementation stages to resolve and verify when Phase 8 implementation begins; they do not block its start. Phase 8 decisions and the start gate are maintained in the canonical [Phase 8 decision record](../../dada-api/docs/phases/phase_8.md).

Record each resolution with its root cause, affected surface, remediation, verification, owner, and completion date.

| ID | Issue | Required documented outcome | Status |
| --- | --- | --- | --- |
| `I8-01` | Object list per image not scrolling | The user should be able to scroll down the object list of an image | **RESOLVED** |
| `I8-02` | Annotation batches: alignment | Image assignments should display all elements within its board | **PENDING** |

## I8-01

The right side panel that displays objects in an image should be scrollable to let the users see all objects annotated in
that image.

**Resolution record**: fixed as a side effect of issue I7-04.

## I8-02

In a project's "Annotation batches", in the dashboard that tracks the "First training annotations", if the "Assignments"
dropdown is expanded, the "Actions" column and other board elements overflow to the right and get cut by the neighboring 
"Validation annotations" board. All elements within a board should be contained by it, without overflowing or mangling its 
contents.

