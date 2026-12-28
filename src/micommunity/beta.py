from enum import IntEnum
from typing import Mapping
from urllib.parse import quote

import requests

from .config import BETA_API_BASE_URL, INFO_URL, RECRUIT_AUTH, USER_AGENT
from .headers import get_headers
from .parsers import info
from .errors import BetaTestingAPIError, BetaTestingAuthError, BetaTestingError


DEFAULT_APPLY_REASON = "I want to test HyperOS beta and report bugs."
MAX_REASON_LENGTH = 1000
SCORE_THRESHOLD = 60


class ApplicationStatus(IntEnum):
    APPROVING = 1
    PASSED = 2
    FAILED = 3

    @property
    def label(self):
        return self.name.title()

    @classmethod
    def from_value(cls, value):
        try:
            return cls(int(value))
        except (TypeError, ValueError):
            return None


def _require_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _require_int(value, name, minimum):
    error = ValueError(f"{name} must be an integer >= {minimum}")
    if isinstance(value, bool):
        raise error
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise error from None
    if not isinstance(value, int) and str(value).strip() != str(number):
        raise error
    if number < minimum:
        raise error
    return number


def _require_test_id(value):
    return _require_int(value, "test_id", 1)


def _require_account(value):
    return _require_text("" if value is None else str(value), "mi_account")


def get_mi_account(headers=None, session=None, timeout=15):
    if headers is None:
        headers = get_headers(silent=True)

    http = session if session is not None else requests
    try:
        response = http.get(INFO_URL, headers=headers, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise BetaTestingError("Could not fetch Mi Community account info") from exc

    try:
        result = info(response)
    except (TypeError, ValueError) as exc:
        raise BetaTestingError("Mi Community returned invalid account info") from exc

    if not isinstance(result, Mapping):
        result = {}
    if not result.get("mid"):
        raise BetaTestingError(
            result.get("message") or "Mi Community account info has no mid"
        )
    return str(result["mid"])


class BetaTestingClient:
    def __init__(
        self,
        auth_token=RECRUIT_AUTH,
        session=None,
        timeout=15,
        base_url=BETA_API_BASE_URL,
    ):
        self.auth_token = auth_token
        self.session = session if session is not None else requests.Session()
        self.timeout = timeout
        self.base_url = base_url.rstrip("/")

    @property
    def headers(self):
        return {
            "authorization": self.auth_token,
            "Connection": "close",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }

    def _request(self, method, path, **kwargs):
        headers = {**self.headers, **kwargs.pop("headers", {})}
        try:
            response = self.session.request(
                method,
                self.base_url + path,
                headers=headers,
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise BetaTestingError("Beta testing request failed") from exc

        status_code = getattr(response, "status_code", None)
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise BetaTestingAPIError(
                "Beta testing service returned invalid JSON", status_code
            ) from exc

        if not isinstance(payload, Mapping):
            raise BetaTestingAPIError(
                "Beta testing service returned an unexpected response", status_code
            )

        code = payload.get("code")
        if (status_code or 200) >= 400 or code != 200:
            message = str(
                payload.get("msg") or "Beta testing request was not successful"
            )
            raise self._error_type(message, status_code, code)(
                message, status_code, code
            )

        return payload.get("data")

    @staticmethod
    def _error_type(message, status_code, code):
        keywords = ("invalid token", "unauthorized", "authorization")
        rejected = (
            status_code in (401, 403)
            or code in (401, 403)
            or any(word in message.lower() for word in keywords)
        )
        return BetaTestingAuthError if rejected else BetaTestingAPIError

    def _request_mapping(self, method, path, **kwargs):
        data = self._request(method, path, **kwargs)
        if not isinstance(data, Mapping):
            raise BetaTestingAPIError("Beta testing service returned unexpected data")
        return data

    def config(self):
        return self._request_mapping("GET", "/config/info")

    def programs(self, mod_device, mi_account):
        mod_device = quote(_require_text(mod_device, "mod_device"), safe="")
        mi_account = quote(_require_account(mi_account), safe="")
        return self._request_mapping("GET", f"/user/test/{mod_device}/{mi_account}")

    def detail(self, test_id):
        test_id = _require_test_id(test_id)
        return self._request_mapping("GET", f"/test/detail/{test_id}")

    def questionnaire_score(self, test_id, mi_account):
        test_id = _require_test_id(test_id)
        mi_account = quote(_require_account(mi_account), safe="")
        data = self._request("GET", f"/questionnaire/score/{test_id}/{mi_account}")
        return _require_int(data, "questionnaire score", 0)

    def apply(
        self,
        test_id,
        mi_account,
        questionnaire_score,
        contact_information=None,
        apply_reason=DEFAULT_APPLY_REASON,
    ):
        param = {
            "testId": _require_test_id(test_id),
            "miAccount": _require_account(mi_account),
            "beeCourse": _require_int(questionnaire_score, "questionnaire_score", 0),
        }

        reason = "" if apply_reason is None else str(apply_reason).strip()
        if len(reason) > MAX_REASON_LENGTH:
            raise ValueError(
                f"apply_reason must not exceed {MAX_REASON_LENGTH} characters"
            )
        if reason:
            param["applyReason"] = reason

        if contact_information is not None:
            param["contactInformation"] = _require_text(
                contact_information, "contact_information"
            )

        return self._request_mapping(
            "POST",
            "/test/apply",
            json={"param": param},
            headers={"Content-Type": "application/json; charset=utf-8"},
        )

    def cancel(self, test_id, mi_account):
        test_id = _require_test_id(test_id)
        mi_account = quote(_require_account(mi_account), safe="")
        return self._request_mapping("GET", f"/test/cancel/{test_id}/{mi_account}")
