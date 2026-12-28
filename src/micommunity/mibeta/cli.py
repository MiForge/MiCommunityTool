import sys

from migate import get_passtoken

from ..beta import (
    MAX_REASON_LENGTH,
    SCORE_THRESHOLD,
    ApplicationStatus,
    BetaTestingClient,
    get_mi_account,
)
from ..config import DEFAULT_AGREEMENT_URL, SID
from ..errors import BetaTestingAPIError, BetaTestingError
from .questionnaire import UnsupportedQuestionnaireError, answer_questionnaire


MOD_DEVICE_PROMPT = "mod_device (ro.product.mod_device, e.g. warhol_eea_global)"


def _status_of(program):
    return ApplicationStatus.from_value(program.get("status"))


def _status_label(program):
    status = _status_of(program)
    if status is not None:
        return status.label
    return program.get("statusName") or "Apply"


def _menu(options=(), back="Back"):
    for number, option in enumerate(options, 1):
        print(f"{number}. {option}")
    print(f"0. {back}")
    return input("\nChoose: ").strip().lower()


def _prompt_text(label):
    while True:
        value = input(f"{label}: ").strip()
        if value:
            return value
        print("Please enter a value.")


def _prompt_reason():
    while True:
        reason = input(
            f"\nReasons for application (max {MAX_REASON_LENGTH} characters): "
        ).strip()
        if len(reason) <= MAX_REASON_LENGTH:
            return reason or None
        print(f"Please do not exceed {MAX_REASON_LENGTH} characters.")


def _confirm(message):
    return input(f"{message} [y/N] ").strip().lower() in ("y", "yes")


def _print_accepted_banner(names):
    print("\n" + "=" * 50)
    print("APPLICATION ACCEPTED")
    print("You have been accepted into:")
    for name in names:
        print(f"- {name}")
    print("=" * 50)


def _print_program(number, program, suffix=""):
    name = (program.get("testName") or "").strip()
    if _status_of(program) == ApplicationStatus.PASSED:
        print(f"{number}. [{program.get('id')}] {name} - Accepted")
        return
    print(
        f"{number}. [{program.get('id')}] {name} - {_status_label(program)}{suffix}"
    )
    if program.get("targetNumber") is not None:
        print(
            f"   Applicants: {program.get('applyNum', '?')} / "
            f"{program['targetNumber']}"
        )


def _print_detail(detail, program, score):
    if _status_of(program) == ApplicationStatus.PASSED:
        _print_accepted_banner([(detail.get("testName") or "").strip()])
    print(f"\n[{detail.get('id')}] {(detail.get('testName') or '').strip()}")
    start = detail.get("testStartTime") or ""
    end = detail.get("testEndTime") or ""
    if start or end:
        print(f"{start} - {end}")
    print(f"Status: {_status_label(program)}")
    print(f"Questionnaire score: {score}")

    sections = (
        ("Description", "description"),
        ("Application criteria", "signCondition"),
        ("Recruiting number", "targetNumber"),
        ("Test method", "testMethod"),
        ("Important test items", "mainTestItem"),
    )
    for title, key in sections:
        value = detail.get(key)
        if value not in (None, ""):
            print(f"\n{title}\n{str(value).strip()}")


class InteractiveBetaTesting:
    def __init__(self, client=None, mi_account=None, pass_token=None, silent=False):
        self.client = client or BetaTestingClient()
        self._mi_account = mi_account
        self._pass_token = pass_token
        self.silent = silent
        self._mod_device = None

    @property
    def pass_token(self):
        if self._pass_token is None:
            self._pass_token = get_passtoken({"sid": SID}, silent=self.silent)
            if not self._pass_token:
                raise BetaTestingError("Xiaomi login did not return a pass token")
        return self._pass_token

    @property
    def mi_account(self):
        if self._mi_account is None:
            self._mi_account = get_mi_account()
        return self._mi_account

    def _load_programs(self):
        if self._mod_device is None:
            self._mod_device = _prompt_text(MOD_DEVICE_PROMPT)
        try:
            return self.client.programs(self._mod_device, self.mi_account)
        except BetaTestingAPIError:
            self._mod_device = None
            raise

    def _entries(self, source):
        data = self._load_programs()
        recruiting = data.get("recruitingTestList") or []
        joined = data.get("myTestList") or []
        accepted = list(dict.fromkeys(
            (program.get("testName") or "").strip()
            for program in recruiting
            if _status_of(program) == ApplicationStatus.PASSED
        ))
        if source == "recruiting":
            entries = [
                (program, source)
                for program in recruiting
                if _status_of(program) != ApplicationStatus.PASSED
            ]
            return entries, accepted

        joined_ids = {program.get("id") for program in joined}
        extra = [
            (program, "recruiting")
            for program in recruiting
            if program.get("id") not in joined_ids
            and _status_of(program) in (
                ApplicationStatus.APPROVING,
                ApplicationStatus.PASSED,
            )
        ]
        return [(program, "my") for program in joined] + extra, accepted

    def _select_program(self, source):
        is_recruiting = source == "recruiting"
        title = "Recruiting programs" if is_recruiting else "My beta programs"
        empty = (
            "No recruiting programs found"
            if is_recruiting
            else "No joined or pending beta programs"
        )

        while True:
            entries, accepted = self._entries(source)
            print(f"\n{title}")
            if accepted and is_recruiting:
                _print_accepted_banner(accepted)

            if entries:
                for number, (program, origin) in enumerate(entries, 1):
                    pending = (
                        source == "my"
                        and origin == "recruiting"
                        and _status_of(program) == ApplicationStatus.APPROVING
                    )
                    suffix = " (pending application)" if pending else ""
                    _print_program(number, program, suffix)
                choice = _menu()
            elif accepted:
                print("No other programs to choose.")
                choice = _menu(("Change mod_device",))
            else:
                print(f"{empty} for mod_device: {self._mod_device}")
                choice = _menu(("Change mod_device",))

            if choice == "0":
                return None
            if not entries and choice == "1":
                self._mod_device = None
            elif choice.isdecimal() and 1 <= int(choice) <= len(entries):
                return entries[int(choice) - 1]
            else:
                print("Please choose a number from the menu.")

    def _questionnaire_score(self, test_id):
        return self.client.questionnaire_score(test_id, self.mi_account)

    def _answer_in_browser(self, url):
        print(f"\nOpen this link in your browser:\n{url}")
        input("Complete it with the same Xiaomi account, then press Enter...")

    def _answer_questionnaire(self, detail, test_id):
        url = detail.get("beeUrl")
        if not url:
            print("No questionnaire link was returned for this program.")
            return None

        try:
            answer_questionnaire(url, self.pass_token)
        except UnsupportedQuestionnaireError as exc:
            print(f"\n{exc}. Continue in your browser.")
            self._answer_in_browser(url)
        except BetaTestingError as exc:
            print(f"\nTerminal questionnaire failed: {exc}")
            print("Continue in your browser.")
            self._answer_in_browser(url)

        score = self._questionnaire_score(test_id)
        print(f"Questionnaire score: {score}")
        return score

    def _apply_form(self, detail, test_id, score):
        risk = (detail.get("riskRemind") or "").strip()
        if risk:
            print(f"\nRisk warning\n{risk}")
            if not _confirm("Continue?"):
                return False

        print(
            "\nWelcome to the application of the Beta Testing. Please fill "
            "in the following information. After passing the review by our "
            "developers, you can join the Beta Testing!"
        )
        reason = _prompt_reason()

        print('\nI agree to the "Xiaomi Internal Test Platform Agreement"')
        print(detail.get("agreementUrl") or DEFAULT_AGREEMENT_URL)
        if not _confirm("Agree and apply?"):
            print("Cancelled.")
            return False

        data = self.client.apply(
            test_id, self.mi_account, score, apply_reason=reason
        )
        print(f"\n{data.get('applyMsg') or 'Application successful'}")
        print("Status is now Approving until Xiaomi reviews it.")
        return True

    def _cancel_program(self, test_id, pending):
        message = (
            f"Cancel your application to program {test_id}?"
            if pending
            else "Are you sure you want to exit the current beta testing?"
        )
        if not _confirm(message):
            return False

        data = self.client.cancel(test_id, self.mi_account)
        print(data.get("msg") or "Cancel successfully")
        return True

    def _program_detail(self, program, source):
        test_id = program["id"]
        detail = self.client.detail(test_id)
        score = self._questionnaire_score(test_id)
        _print_detail(detail, program, score)

        while True:
            status = _status_of(program)
            pending = status == ApplicationStatus.APPROVING
            can_apply = source == "recruiting" and status not in (
                ApplicationStatus.APPROVING,
                ApplicationStatus.PASSED,
            )

            if can_apply:
                options = ("Apply", "Answer")
            elif pending:
                options = ("Cancel application",)
            else:
                options = ("Exit beta testing",)

            print()
            choice = _menu(options)
            if choice == "0":
                return

            try:
                if can_apply and choice == "1":
                    if score <= SCORE_THRESHOLD:
                        print(f"You need {SCORE_THRESHOLD} points to proceed")
                    elif self._apply_form(detail, test_id, score):
                        program = {
                            **program,
                            "status": int(ApplicationStatus.APPROVING),
                            "statusName": "Approving",
                        }
                elif can_apply and choice == "2":
                    new_score = self._answer_questionnaire(detail, test_id)
                    if new_score is not None:
                        score = new_score
                elif not can_apply and choice == "1":
                    if self._cancel_program(test_id, pending):
                        return
                else:
                    print("Please choose a number from the menu.")
            except (BetaTestingError, RuntimeError, ValueError) as exc:
                print(f"Error: {exc}", file=sys.stderr)

    def _open_program_list(self, source):
        selected = self._select_program(source)
        if selected is not None:
            self._program_detail(*selected)

    def _faq_line(self):
        try:
            config = self.client.config()
        except BetaTestingError:
            return ""
        text = config.get("text") or "Beta Testing FAQs >>"
        return f"{text} {config.get('url') or ''}".strip()

    def run(self):
        self.pass_token
        faq = self._faq_line()
        actions = {
            "1": lambda: self._open_program_list("recruiting"),
            "2": lambda: self._open_program_list("my"),
        }
        options = ("Recruiting programs", "My beta programs")

        while True:
            print("\nXiaomi Community Beta testing")
            if faq:
                print(faq)
            print()
            choice = _menu(options, back="Exit")
            if choice == "0":
                return 0
            if choice not in actions:
                print("Please choose a number from 0 to 2.")
                continue
            try:
                actions[choice]()
            except (BetaTestingError, RuntimeError, ValueError) as exc:
                print(f"Error: {exc}", file=sys.stderr)


def main(argv=None, silent=False):
    if argv is None:
        argv = sys.argv[1:]
    if argv:
        print("Usage: mibeta", file=sys.stderr)
        print("Run mibeta with no arguments and use the menu.", file=sys.stderr)
        return 2

    try:
        return InteractiveBetaTesting(silent=silent).run()
    except (BetaTestingError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        return 0
