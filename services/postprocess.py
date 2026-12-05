import re


class InternalError(Exception):
    pass


def is_dont_know(text: str) -> bool:
    normalized = text.strip().rstrip(".!").casefold()
    return normalized == "не знаю"


def postprocess(raw: str) -> str:
    text = raw.strip()
    prev = None
    max_iterations = 10  # защита от бесконечного цикла
    iteration = 0
    while text != prev and iteration < max_iterations:
        prev = text
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        text = re.sub(
            r"^(?:вот\s+ответ|ответ)\s*[:\-—]?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = text.strip()
        iteration += 1

    text = re.sub(r"\s+", " ", text).strip()

    if not text or len(text) > 200:
        raise InternalError("Недопустимая длина ответа модели")

    if is_dont_know(text):
        return "Не знаю"

    return text
