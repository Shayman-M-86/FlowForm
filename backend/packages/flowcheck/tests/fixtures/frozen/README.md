# Frozen application parts

Tests that check FlowCheck against real application code use a copy of the
application with these files installed (`support.frozen_repository`), so the
application can keep changing without changing what the tests prove:

- `errors.py`: the failure pipeline as it was before it became one handler per
  category: a problem-details converter, a catch-all exception handler and an
  exception logging hook that classifies the exception again through the
  `RESPONSES` table. The failure model, its Z3 rules and the behaviour
  measurements are tested on it.
- `health_service.py`: a readiness probe that stacks four execution mechanisms
  on one path (loop, try, with, async with), for the structural measurements.

`support.frozen_repository` also wires `errors.py` in, as the application
used to: `exception_handlers()` on the Litestar app, `problem_details_plugin()`
among the plugins, and `log_exception` as the exception logging hook.
