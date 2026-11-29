from ..journey import Journey, JourneyDef, Subject, to_journey
from .correction import correction_journeys
from .gate import gate_journeys
from .lifecycle import lifecycle_journeys

# Every journey as subject-neutral data. The same definitions run against odd and against the upstream oracle.
JOURNEY_DEFS: list[JourneyDef] = [*lifecycle_journeys, *correction_journeys, *gate_journeys]


def journeys_for(subject: Subject) -> list[Journey]:
    """The journeys bound to a subject, ready for `run_journey`."""
    return [to_journey(d, subject) for d in JOURNEY_DEFS]
