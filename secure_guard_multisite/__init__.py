# -*- coding: utf-8 -*-
from . import models
from . import controllers
from . import wizard


def post_init_hook(env):
    """Existing tenants get a deployment profile (and its immutable deployment ID) at install."""
    env['secure.guard.deployment'].sudo()._provision_existing()
