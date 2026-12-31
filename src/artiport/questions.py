import re
from html.parser import HTMLParser

FORM = "data-artiport-answers"
QUESTION = "data-question"
_QUESTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_TOGGLES = {"radio", "checkbox"}
_NOT_ANSWERS = {"hidden", "button", "submit", "reset", "image"}


class QuestionForms(HTMLParser):
    """Checks the question forms of a package's pages before anyone has to answer them."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems, self.strays = [], []
        self.ids = set()

    def page(self, name, html):
        self.reset()
        self.name, self.form, self.fieldsets = name, None, []
        self.stray = self.template = 0
        self.legend = False
        self.feed(html)
        self.close()
        if self.stray:
            self.strays.append(f"{name} has {self.stray} answer field(s) outside a <form {FORM}>")

    def problem(self, text):
        self.problems.append(f"{self.name}: {text}")

    @property
    def question(self):
        return next((item for item in reversed(self.fieldsets) if item), None)

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == "template":
            self.template += 1
        if self.template:
            return
        if tag == "form" and FORM in attributes:
            self.form = 0
        elif tag == "fieldset":
            self.fieldsets.append(self._begin(attributes) if QUESTION in attributes else None)
        elif tag == "legend":
            self.legend = True
        elif tag in {"input", "select", "textarea"}:
            self._field(tag, attributes)

    def _begin(self, attributes):
        key = attributes[QUESTION] or ""
        if self.form is None:
            self.problem(f"question {key!r} is outside a <form {FORM}>")
        else:
            self.form += 1
        if not _QUESTION_ID.fullmatch(key):
            self.problem(f"question ID {key!r} needs 1-64 letters, digits, dots, dashes or _")
        if key in self.ids:
            self.problem(f"question ID {key!r} is used twice")
        self.ids.add(key)
        return {"id": key, "legend": "", "fields": 0}

    def _field(self, tag, attributes):
        kind = attributes.get("type", "text").lower() if tag == "input" else tag
        if kind in _NOT_ANSWERS:
            return
        if kind == "file":
            if self.question:
                self.problem(
                    f"question {self.question['id']!r} has a file field; Artiport lets "
                    "the user attach files to every answer"
                )
            return
        if not self.question:
            self.stray += (kind in _TOGGLES or kind == "textarea") and "readonly" not in attributes
            return
        self.question["fields"] += 1
        needed = ["name", "value"] if kind in _TOGGLES else ["name"]
        for attribute in needed:
            if not attributes.get(attribute):
                self.problem(f"a {kind} of question {self.question['id']!r} has no {attribute}")
        if "checked" in attributes:
            self.problem(f"question {self.question['id']!r} has an answer selected in advance")

    def handle_data(self, data):
        if self.legend and self.question:
            self.question["legend"] += data

    def handle_endtag(self, tag):
        if tag == "template":
            self.template = max(0, self.template - 1)
        elif self.template:
            return
        elif tag == "legend":
            self.legend = False
        elif tag == "fieldset" and self.fieldsets:
            self._end(self.fieldsets.pop())
        elif tag == "form" and self.form is not None:
            if not self.form:
                self.problem("the question form has no questions")
            self.form = None

    def _end(self, question):
        if question and not question["legend"].strip():
            self.problem(f"question {question['id']!r} has no <legend> with the question")
        if question and not question["fields"]:
            self.problem(f"question {question['id']!r} has no answer fields")
