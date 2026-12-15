"""Composición de cuadros para la interfaz: ajuste a pantalla y cámara doble.

Se mantiene separado de Tk para poder probarlo sin ventana y para que el
cálculo sea idéntico en Windows 7 (Python 3.8) y Windows 10/11.
"""

from __future__ import annotations

import math
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

# Modos de ajuste del video dentro de cada panel.
MODE_FILL = "llenar"      # ocupa todo el panel; recorta bordes sin deformar
MODE_FIT = "completo"     # muestra la imagen entera (puede dejar franjas)
MODE_STRETCH = "estirar"  # ocupa todo el panel deformando ligeramente
FIT_MODES = (MODE_FILL, MODE_FIT, MODE_STRETCH)
MODE_LABELS = {
    MODE_FILL: "Llenar",
    MODE_FIT: "Completa",
    MODE_STRETCH: "Estirar",
}

BACKGROUND = (5, 8, 13)
SEPARATOR_COLOR = (255, 32, 32)

# La genérica entrega dos lentes apiladas en un solo cuadro (640 × 720 en el
# substream, 2304 × 2592 en el principal). Cada mitad es 16:9.
_DUAL_MIN_RATIO = 0.95
# Apiladas miden 8:9 y lado a lado 32:9; el punto de equilibrio es 16:9.
# En una pantalla 16:9 se prefieren apiladas (conservan el ancho completo de
# cada lente); en paneles muy anchos, como la fila inferior de la vista de
# tres cámaras, se colocan lado a lado.
_SIDE_BY_SIDE_PANEL_RATIO = 1.9

# Hasta esta diferencia de proporción "Llenar" solo recorta (Arlo 16:9 en
# monitores 16:10, 21:9 o teléfonos). Por encima combina recorte y estirado.
_MAX_PURE_CROP_RATIO = 1.3

Box = Tuple[int, int, int, int]


def normalize_mode(mode: str) -> str:
    value = (mode or "").strip().lower()
    return value if value in FIT_MODES else MODE_FILL


def next_mode(mode: str) -> str:
    current = normalize_mode(mode)
    return FIT_MODES[(FIT_MODES.index(current) + 1) % len(FIT_MODES)]


def stack_arlo_pair(width: int, height: int) -> bool:
    """En monitores 4:3 o 16:10, dos filas dan más espacio a cada video 16:9."""
    return 0 < width * 3 < height * 5


def is_dual_stacked(width: int, height: int) -> bool:
    return width > 0 and height >= width * _DUAL_MIN_RATIO


def arrange_dual(rgb: np.ndarray, panel_width: int, panel_height: int) -> Tuple[np.ndarray, str]:
    """Devuelve el cuadro reordenado y la orientación de la línea separadora.

    "h": lentes apiladas, línea horizontal. "v": lado a lado, línea vertical.
    """
    height = rgb.shape[0] - (rgb.shape[0] % 2)
    half = height // 2
    if panel_height > 0 and panel_width / panel_height >= _SIDE_BY_SIDE_PANEL_RATIO:
        top = rgb[:half]
        bottom = rgb[half:height]
        return np.hstack((top, bottom)), "v"
    return rgb[:height], "h"


def placement(
    source_width: int,
    source_height: int,
    width: int,
    height: int,
    mode: str,
) -> Tuple[Box, Box]:
    """Calcula (recorte en origen, destino en panel) para cada modo."""
    mode = normalize_mode(mode)
    full = (0, 0, source_width, source_height)
    if mode == MODE_STRETCH:
        return full, (0, 0, width, height)
    scale_x = width / source_width
    scale_y = height / source_height
    if mode == MODE_FIT:
        scale = min(scale_x, scale_y)
        dest_w = max(1, int(round(source_width * scale)))
        dest_h = max(1, int(round(source_height * scale)))
        dest_x = (width - dest_w) // 2
        dest_y = (height - dest_h) // 2
        return full, (dest_x, dest_y, dest_w, dest_h)
    cover = max(scale_x, scale_y)
    fit = min(scale_x, scale_y)
    if cover / fit <= _MAX_PURE_CROP_RATIO:
        scale = cover
    else:
        # Proporciones muy distintas (p. ej. la genérica doble en 16:9): en
        # vez de recortar media imagen, se reparte la diferencia entre un
        # recorte moderado y un estirado moderado. Sigue sin franjas.
        scale = math.sqrt(cover * fit)
    visible_w = min(source_width, max(1, int(round(width / scale))))
    visible_h = min(source_height, max(1, int(round(height / scale))))
    crop_x = (source_width - visible_w) // 2
    crop_y = (source_height - visible_h) // 2
    return (crop_x, crop_y, crop_x + visible_w, crop_y + visible_h), (0, 0, width, height)


def _fit_lenses(rgb: np.ndarray, width: int, height: int) -> Image.Image:
    """Dar a la línea divisoria su propio espacio, sin pintar sobre las lentes."""
    vertical = width / height >= _SIDE_BY_SIDE_PANEL_RATIO
    thickness = max(2, min(width, height) // 160)
    area_w = (width - thickness) // 2 if vertical else width
    area_h = height if vertical else (height - thickness) // 2
    middle = rgb.shape[0] // 2
    canvas = Image.new("RGB", (width, height), BACKGROUND)
    for index, lens in enumerate((rgb[:middle], rgb[middle:])):
        _, (_, _, w, h) = placement(lens.shape[1], lens.shape[0], area_w, area_h, MODE_FIT)
        image = Image.fromarray(np.ascontiguousarray(lens)).resize((w, h), Image.BILINEAR)
        x = (width - w) // 2
        y = (height - h) // 2
        if vertical:
            split = (width - thickness) // 2
            x = split + thickness if index else split - w
            if not index:
                canvas.paste(SEPARATOR_COLOR, (split, y, split + thickness, y + h))
        else:
            split = (height - thickness) // 2
            y = split + thickness if index else split - h
            if not index:
                canvas.paste(SEPARATOR_COLOR, (x, split, x + w, split + thickness))
        canvas.paste(image, (x, y))
    return canvas


def compose(
    frame_bgr: np.ndarray,
    width: int,
    height: int,
    mode: str,
    dual: bool = False,
) -> Image.Image:
    """Genera la imagen final del panel, sin franjas en modo llenar/estirar."""
    rgb = frame_bgr[:, :, ::-1]
    orientation: Optional[str] = None
    if dual and rgb.shape[0] >= 2 and is_dual_stacked(rgb.shape[1], rgb.shape[0]):
        if normalize_mode(mode) == MODE_FIT and min(width, height) >= 4:
            return _fit_lenses(rgb, width, height)
        rgb, orientation = arrange_dual(rgb, width, height)

    source_h, source_w = rgb.shape[:2]
    crop, dest = placement(source_w, source_h, width, height, mode)
    x0, y0, x1, y1 = crop
    dest_x, dest_y, dest_w, dest_h = dest
    region = np.ascontiguousarray(rgb[y0:y1, x0:x1])
    image = Image.fromarray(region).resize((dest_w, dest_h), Image.BILINEAR)

    if (dest_x, dest_y, dest_w, dest_h) == (0, 0, width, height):
        canvas = image
    else:
        canvas = Image.new("RGB", (width, height), BACKGROUND)
        canvas.paste(image, (dest_x, dest_y))

    if orientation is not None:
        thickness = max(2, min(width, height) // 160)
        draw = ImageDraw.Draw(canvas)
        if orientation == "h":
            boundary = source_h / 2
            y = dest_y + (boundary - y0) * dest_h / max(1, y1 - y0)
            top = int(round(y - thickness / 2))
            draw.rectangle(
                (dest_x, top, dest_x + dest_w - 1, top + thickness - 1),
                fill=SEPARATOR_COLOR,
            )
        else:
            boundary = source_w / 2
            x = dest_x + (boundary - x0) * dest_w / max(1, x1 - x0)
            left = int(round(x - thickness / 2))
            draw.rectangle(
                (left, dest_y, left + thickness - 1, dest_y + dest_h - 1),
                fill=SEPARATOR_COLOR,
            )
    return canvas
