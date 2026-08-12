"""Stable public error codes for structured crawl tools."""


class StructuredCrawlError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class InvalidCrawlRequest(StructuredCrawlError):
    pass


INVALID_QUERY_CONTRACT = "INVALID_QUERY_CONTRACT"
LOGIN_INDETERMINATE = "LOGIN_INDETERMINATE"
