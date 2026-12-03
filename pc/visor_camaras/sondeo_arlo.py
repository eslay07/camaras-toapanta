"""Comprobación aislada de la protección web de Arlo.

Se ejecuta en un proceso aparte (``python -m visor_camaras.sondeo_arlo``):
si la biblioteca de red falla a nivel nativo (como curl_cffi en Windows 7,
que cierra el programa con "Microsoft Visual C++ Runtime"), solo muere este
proceso y el visor sigue abierto.

Uso: python -m visor_camaras.sondeo_arlo BACKEND IMITACION AGENTE
Imprime una línea: "ok", un código HTTP o "error NombreDeExcepcion".
"""

from __future__ import annotations

import sys
import time

PROBE_URL = "https://ocapi-app.arlo.com/api/getFactors?data={}"


def probe(backend: str, impersonate: str, agent: str, timeout: float = 12) -> str:
    # Copia de los agentes de PyAarlo 0.8 para no importar PyAarlo aquí.
    user_agent = {
        "arlo": "(iPhone15,2 18_1_1) iOS Arlo 5.4.3",
        "linux": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
        ),
    }.get(agent, "(iPhone15,2 18_1_1) iOS Arlo 5.4.3")
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-GB,en;q=0.9,en-US;q=0.8",
        "Cache-Control": "no-cache",
        "Origin": "https://my.arlo.com",
        "Referer": "https://my.arlo.com/",
        "User-Agent": user_agent,
        "X-Service-Version": "3",
        "X-User-Device-Type": "BROWSER",
    }
    url = PROBE_URL.format(int(time.time()))
    try:
        if backend == "curl_cffi":
            from curl_cffi import requests as cffi_requests

            response = cffi_requests.get(
                url, headers=headers, impersonate=impersonate or "chrome", timeout=timeout
            )
        else:
            import cloudscraper

            scraper = cloudscraper.create_scraper(disableCloudflareV1=True)
            response = scraper.get(url, headers=headers, timeout=timeout)
    except Exception as exc:
        return f"error {exc.__class__.__name__}"
    content_type = str(response.headers.get("Content-Type", "")).lower()
    if "json" in content_type:
        return "ok" if response.status_code != 429 else "429"
    return str(response.status_code)


def main(argv: list) -> int:
    backend = argv[1] if len(argv) > 1 else "cloudscraper"
    impersonate = argv[2] if len(argv) > 2 and argv[2] != "-" else ""
    agent = argv[3] if len(argv) > 3 else "arlo"
    print(probe(backend, impersonate, agent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
