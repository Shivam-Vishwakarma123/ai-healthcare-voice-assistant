from __future__ import annotations

from reportlab.graphics.barcode import qrencoder

_EC_LEVELS = {
    "L": qrencoder.QRErrorCorrectLevel.L,
    "M": qrencoder.QRErrorCorrectLevel.M,
    "Q": qrencoder.QRErrorCorrectLevel.Q,
    "H": qrencoder.QRErrorCorrectLevel.H,
}


def generate_qr_svg(
    data: str,
    *,
    box_size: int = 4,
    border: int = 2,
    ec_level: str = "M",
    dark_color: str = "#0b1f1a",
    light_color: str = "#ffffff",
) -> str:
    """Renders a standards-compliant ISO/IEC 18004 QR code as inline SVG using ReportLab.

    Zero external network calls and zero extra dependencies.
    """
    payload = (data or "").strip()
    if not payload:
        raise ValueError("QR code payload cannot be empty.")
    level = _EC_LEVELS.get((ec_level or "M").upper(), qrencoder.QRErrorCorrectLevel.M)
    qr = qrencoder.QRCode(None, level)
    qr.addData(payload)
    qr.make()
    modules = qr.modules
    count = len(modules)
    dim = (count + border * 2) * box_size

    path_parts: list[str] = []
    for row_idx, row in enumerate(modules):
        y = (row_idx + border) * box_size
        for col_idx, cell in enumerate(row):
            if cell:
                x = (col_idx + border) * box_size
                path_parts.append(f"M{x},{y}h{box_size}v{box_size}h-{box_size}z")

    path_d = "".join(path_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges" role="img" '
        f'aria-label="QR Code">'
        f'<rect width="{dim}" height="{dim}" fill="{light_color}"/>'
        f'<path d="{path_d}" fill="{dark_color}"/>'
        f"</svg>"
    )
