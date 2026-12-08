# -*- coding: utf-8 -*-
"""Keeps the REST service layer out of reach of Odoo's generic RPC.

Odoo lets ANY logged-in user (internal or portal) call ANY public model method, i.e. one whose
name does not start with an underscore, through ``/web/dataset/call_kw``. Neither model access
rights nor record rules are checked before such a call; only what the method itself touches is.
The service models (``secure.guard.*.service``) are meant to be called by the REST controllers
only, and the controllers run them in a superuser environment (``request.env(su=True)``).

``service_only`` makes that explicit: a public service method refuses to run unless its
environment is a superuser one. A logged-in user calling it over RPC gets an AccessError.
Decorate the CLASS, so a method added later is protected without anyone remembering to do it.
"""
import functools

from odoo.exceptions import AccessError

_MESSAGE = 'This method is part of the REST service layer and cannot be called remotely.'


def _wrap(fn):
    @functools.wraps(fn)
    def guarded(self, *args, **kwargs):
        if not self.env.su:
            raise AccessError(_MESSAGE)
        return fn(self, *args, **kwargs)
    guarded._sg_service_only = True
    return guarded


def service_only(cls):
    """Class decorator: wrap every public plain function defined directly on ``cls``."""
    for name, value in list(vars(cls).items()):
        if name.startswith('_') or not callable(value) or isinstance(value, (staticmethod, classmethod)):
            continue
        setattr(cls, name, _wrap(value))
    return cls
