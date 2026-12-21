"""Desde dónde llega cada petición: este PC, la red de la oficina o internet (por el túnel)."""

from __future__ import annotations

from fastapi import Request

_REENVIO = ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded")


def ip(request: Request) -> str:
    """La IP de quien pide. Por un túnel (Tailscale, Cloudflare…) todo llega desde 127.0.0.1: entonces vale la
    que manda el túnel, para que cada visitante cuente aparte (intentos de clave) y nunca como este PC."""
    h = request.headers
    if h.get("cf-connecting-ip"):
        return "tunel:" + h["cf-connecting-ip"].strip()
    if h.get("x-forwarded-for"):
        return "tunel:" + h["x-forwarded-for"].split(",")[-1].strip()
    if any(k in h for k in _REENVIO):
        return "tunel:?"
    return request.client.host if request.client else "?"


def es_este_pc(request: Request) -> bool:
    return ip(request) in ("127.0.0.1", "::1")


def origen(request: Request) -> str:
    """«este PC», «internet» o «red local»."""
    i = ip(request)
    return "este PC" if i in ("127.0.0.1", "::1") else "internet" if i.startswith("tunel") else "red local"
