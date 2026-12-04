"""Email: render FlowForm's templates and submit them to AWS SES.

The capability's core knows nothing about who runs it:

    service.py   ``EmailService``: render a template pair, submit one message
    errors.py    ``EmailSendError``, the one failure callers see
    templates/   HTML and plain-text templates, rendered with Jinja2

Each consumer gets a thin adapter beside it, and imports only that:

    api.py       Litestar: the lifespan that keeps SES open for the app's
                 lifetime and the ``email`` dependency feature routers use
    worker.py    background workers: a scaffold until workers exist

Callers prepare everything an email shows (recipient, names, the complete
action URL); the capability renders and submits it. Permissions, tokens and
recording the result stay with the calling feature or workflow.
"""
