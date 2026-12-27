"""Build the Windows multi-resolution application icon from vector geometry."""
from pathlib import Path
import struct
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath


def render(size):
    image = QImage(1024, 1024, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(4, 4)
    p.setPen(Qt.NoPen)
    gradient = QLinearGradient(32, 0, 210, 245)
    gradient.setColorAt(0, QColor("#ab93ff"))
    gradient.setColorAt(1, QColor("#5532e2"))
    p.setBrush(gradient)
    p.drawRoundedRect(QRectF(6, 6, 244, 244), 62, 62)
    path = QPainterPath()
    path.moveTo(55, 66)
    path.quadTo(51, 51, 66, 55)
    for pt in [(196, 107), (145, 126), (201, 182), (182, 201), (126, 145), (107, 196)]:
        path.lineTo(*pt)
    path.closeSubpath()
    p.fillPath(path, QColor("white"))
    p.setBrush(QColor("#64ffdb"))
    p.drawEllipse(QRectF(164, 40, 50, 50))
    p.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(buf, "PNG")
    return bytes(data)


sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
header = struct.pack("<HHH", 0, 1, len(sizes))
payload = b""
for size in sizes:
    png = render(size)
    header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png),
                          6 + 16 * len(sizes) + len(payload))
    payload += png
Path("reach.ico").write_bytes(header + payload)
