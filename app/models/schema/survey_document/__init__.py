"""The survey document: authored survey content, and the answers given to it.

Independent of transport and storage. ``SurveyContent`` is a survey's whole
document: sections of blocks, each block content or an answerable field, and
an optional workflow of rules over the answers. Each field states what it
accepts (``AnswerSpec``), and an answer is checked against a spec
(``AnswerData``: answered with an ``AnswerValue``, or cleared).
"""

from app.models.schema.survey_document.answer_spec import AnswerSpec
from app.models.schema.survey_document.answer_value import AnswerValue
from app.models.schema.survey_document.answers import AnswerData
from app.models.schema.survey_document.document import SurveyContent

__all__ = ["AnswerData", "AnswerSpec", "AnswerValue", "SurveyContent"]
