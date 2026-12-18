# -*- coding: utf-8 -*-
"""Adapters de provedores logísticos."""

from .base import ErroProvedor, ProvedorBase, obter_provedor
from .correios import CorreiosProvedor
from .melhor_envio import MelhorEnvioProvedor
from .superfrete import SuperFreteProvedor

__all__ = [
    "ErroProvedor",
    "ProvedorBase",
    "obter_provedor",
    "CorreiosProvedor",
    "MelhorEnvioProvedor",
    "SuperFreteProvedor",
]