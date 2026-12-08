# -*- coding: utf-8 -*-
"""API error type shared by the service layer and the HTTP controllers."""


class SGError(Exception):
    """An error that maps 1:1 onto the documented error envelope.

    ``code`` is the stable machine-readable identifier the clients switch on
    (see browser/docs/client-contract.md); ``message`` is safe to show to a user and
    must never contain secrets, serials, hashes or internal details.
    """

    def __init__(self, code, message, status=400, details=None, retry_after=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
        self.retry_after = retry_after


def invalid_license():
    # Same answer for: unknown serial, serial of another tenant, malformed serial.
    return SGError('sg.license.invalid', 'The licence key was not recognised.', 401)


def auth_failed():
    return SGError('sg.device.auth_failed', 'Device authentication failed.', 401)


def bad_request(message='The request is not valid.'):
    return SGError('sg.request.invalid', message, 400)
