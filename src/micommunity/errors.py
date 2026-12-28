class BetaTestingError(Exception):
    def __init__(self, message, status_code=None, code=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class BetaTestingAuthError(BetaTestingError):
    pass


class BetaTestingAPIError(BetaTestingError):
    pass
