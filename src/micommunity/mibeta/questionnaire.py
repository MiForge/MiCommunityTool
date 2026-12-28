import base64
import hashlib
import html
import json
import re
from urllib.parse import quote, urlparse

import requests

from ..config import SERVICE_LOGIN_URL
from ..errors import BetaTestingError


class QuestionnaireError(BetaTestingError):
    pass


class UnsupportedQuestionnaireError(QuestionnaireError):
    pass


def _clean_text(value):
    text = html.unescape(str(value or ""))
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def _post_json(session, url, payload, headers):
    try:
        response = session.post(url, data=payload, headers=headers, timeout=20)
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise QuestionnaireError("Questionnaire request failed") from exc
    if not isinstance(result, dict) or result.get("code") != 200:
        code = result.get("code") if isinstance(result, dict) else None
        message = result.get("message") if isinstance(result, dict) else None
        raise QuestionnaireError(
            message or "Questionnaire request was not successful", code=code
        )
    return result.get("data")


def _sid_for_host(host):
    region = host.split(".")[0]
    if region == "sg":
        region = "sgp"
    return f"miuibeehive_{region}"


def _login(session, headers, origin, home_url, pass_token):
    sid = _sid_for_host(urlparse(origin).netloc)
    if not pass_token:
        raise QuestionnaireError("Xiaomi login did not return a pass token")

    for name, value in pass_token.items():
        session.cookies.set(name, value, domain=".xiaomi.com")

    try:
        response = session.get(
            SERVICE_LOGIN_URL,
            params={"sid": sid, "_json": "true"},
            headers=headers,
            timeout=20,
        )
        response.raise_for_status()
        service_data = json.loads(response.text[response.text.find("{") :])
        nonce = service_data["nonce"]
        ssecurity = service_data["ssecurity"]
        location = service_data["location"]
        client_sign = quote(
            base64.b64encode(
                hashlib.sha1(f"nonce={nonce}&{ssecurity}".encode()).digest()
            )
        )
        separator = "&" if "?" in location else "?"
        response = session.get(
            location + separator + "clientSign=" + client_sign,
            headers=headers,
            timeout=20,
        )
        response.raise_for_status()
        response = session.get(
            origin + "/api/passport",
            params={"from": home_url + "?loginBack=1"},
            headers=headers,
            timeout=20,
        )
        response.raise_for_status()
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise QuestionnaireError("Could not log in to the questionnaire") from exc

    if "SESSION" not in session.cookies.get_dict():
        raise QuestionnaireError("Questionnaire login did not create a session")


def _choose_answers(subject):
    choices = subject.get("choice") or []
    question_type = subject.get("type")
    if question_type not in (1, 2) or not choices:
        raise UnsupportedQuestionnaireError(
            f"Unsupported question type: {question_type}"
        )

    print()
    print(
        f"{subject.get('index')}/{subject.get('count')}. "
        f"{_clean_text(subject.get('content'))}"
    )
    for number, choice in enumerate(choices, 1):
        print(f"{number}. {_clean_text(choice.get('content'))}")

    config = subject.get("config") or {}
    min_choose = config.get("minChoose") or (1 if subject.get("mustAnswer") else 0)
    max_choose = config.get("maxChoose") or len(choices)

    while True:
        if question_type == 1:
            raw = input("Choose one number: ").strip()
            parts = [raw] if raw else []
        else:
            raw = input("Choose numbers separated by commas: ").strip()
            parts = [part for part in re.split(r"[,\s]+", raw) if part]

        try:
            numbers = [int(part) for part in parts]
        except ValueError:
            print("Please enter numbers only.")
            continue
        if len(numbers) != len(set(numbers)):
            print("Please do not repeat a number.")
            continue
        if any(number < 1 or number > len(choices) for number in numbers):
            print(f"Please choose numbers from 1 to {len(choices)}.")
            continue
        if question_type == 1 and len(numbers) != 1:
            print("Please choose one number.")
            continue
        if len(numbers) < min_choose:
            print(f"Please choose at least {min_choose}.")
            continue
        if len(numbers) > max_choose:
            print(f"Please choose at most {max_choose}.")
            continue

        selected = [choices[number - 1] for number in numbers]
        other = ""
        if any(choice.get("other") for choice in selected):
            other = input("Other: ").strip()
            if any(choice.get("otherInputRequired") for choice in selected) and not other:
                print("Please enter the other answer.")
                continue
        return [choice["id"] for choice in selected], other


def answer_questionnaire(url, pass_token):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc.endswith(".beehive.miui.com"):
        raise UnsupportedQuestionnaireError("Unsupported questionnaire link")

    path_parts = [part for part in parsed.path.split("/") if part]
    if not path_parts:
        raise UnsupportedQuestionnaireError("Unsupported questionnaire link")

    origin = f"{parsed.scheme}://{parsed.netloc}"
    survey_info = path_parts[0]
    bee_url = f"{origin}/{survey_info}"
    home_url = bee_url + "/desktop/home"
    question_url = bee_url + "/mobile/question"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 10; K) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/159.0.0.0 Mobile Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Origin": origin,
        "Referer": home_url,
    }

    session = requests.Session()
    _login(session, headers, origin, home_url, pass_token)

    try:
        response = session.get(home_url, headers=headers, timeout=20)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise QuestionnaireError("Could not open the questionnaire") from exc

    location = _post_json(
        session,
        origin + "/api/location",
        {"surveyInfo": survey_info, "userId": "", "appname": ""},
        headers,
    ) or {}
    survey = location.get("survey") or {}
    survey_id = survey.get("id")
    subject = location.get("subject") or {}
    if not survey_id:
        raise QuestionnaireError("Questionnaire did not return a survey ID")

    if not subject.get("questionId") and subject.get("status") != 1:
        _post_json(
            session,
            origin + "/api/start",
            {
                "surveyId": str(survey_id),
                "channel": "",
                "deviceInfo": "",
                "locale": "en",
            },
            headers,
        )
        headers["Referer"] = question_url
        subject = _post_json(
            session,
            origin + "/api/currSubject",
            {"surveyId": str(survey_id), "channel": "", "deviceInfo": ""},
            headers,
        ) or {}

    headers["Referer"] = question_url
    while subject.get("status") != 1 and subject.get("questionId") != -1:
        if not subject.get("questionId"):
            raise QuestionnaireError("Questionnaire returned no current question")
        choice_ids, other = _choose_answers(subject)
        _post_json(
            session,
            origin + "/api/commitAnswer",
            {
                "surveyId": str(survey_id),
                "channel": "",
                "questionId": str(subject["questionId"]),
                "type": str(subject["type"]),
                "respondent": "",
                "result": json.dumps(
                    {"choose": choice_ids, "other": other},
                    separators=(",", ":"),
                ),
                "sign": "",
                "finish": "0",
            },
            headers,
        )
        subject = _post_json(
            session,
            origin + "/api/currSubject",
            {"surveyId": str(survey_id), "channel": "", "deviceInfo": ""},
            headers,
        ) or {}

    print("\nQuestionnaire finished.")
    return subject.get("score")
