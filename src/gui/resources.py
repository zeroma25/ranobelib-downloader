"""
Модуль графических ресурсов и UI-констант.
"""

from collections import OrderedDict
from typing import Any, Optional, Tuple

from PyQt6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QGuiApplication, QIcon, QIconEngine, QImage, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from .theme import get_theme_tokens


SVG_BTN_OPEN_FILE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#2a82da" d="M6 2c-1.094 0-2 .906-2 2v16c0 1.094.906 2 2 2h12c1.094 0 2-.906 2-2V8l-6-6zm0 2h7v5h5v11H6zm2 8v2h8v-2zm0 4v2h8v-2z"/>'
    '</svg>'
)

SVG_BTN_OPEN_FOLDER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fcc419" d="M20 6h-8l-1.414-1.414A2 2 0 0 0 9.172 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V8c0-1.1-.9-2-2-2m0 12H4V8h16z"/>'
    '</svg>'
)

SVG_STEP_PREPARE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#2a82da" d="M8.625 8.5h-4.5a1 1 0 0 1-1-1V3a1 1 0 0 1 2 0v3.5h3.5a1 1 0 0 1 0 2 M21 13a1 1 0 0 1-1-1A7.995 7.995 0 0 0 5.08 8.001a1 1 0 0 1-1.731-1.002A9.995 9.995 0 0 1 22 12a1 1 0 0 1-1 1m-1.125 9a1 1 0 0 1-1-1v-3.5h-3.5a1 1 0 0 1 0-2h4.5a1 1 0 0 1 1 1V21a1 1 0 0 1-1 1 M12 22A10.01 10.01 0 0 1 2 12a1 1 0 0 1 2 0 7.995 7.995 0 0 0 14.92 3.999 1 1 0 0 1 1.731 1.002A10.03 10.03 0 0 1 12 22"/>'
    '</svg>'
)

SVG_STEP_DOWNLOAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<g fill="none" stroke="#2a82da" stroke-linecap="round" stroke-linejoin="round" stroke-width="2">'
    '<path d="M12 15V3m9 12v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
    '<path d="m7 10 5 5 5-5"/>'
    '</g>'
    '</svg>'
)

SVG_STEP_IMAGES = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#2a82da" d="m20.713 8.128-.246.566a.506.506 0 0 1-.934 0l-.246-.566a4.36 4.36 0 0 0-2.22-2.25l-.759-.339a.53.53 0 0 1 0-.963l.717-.319a4.37 4.37 0 0 0 2.251-2.326l.253-.611a.506.506 0 0 1 .942 0l.253.61a4.37 4.37 0 0 0 2.25 2.327l.718.32a.53.53 0 0 1 0 .962l-.76.338a4.36 4.36 0 0 0-2.219 2.251M2.992 3H14v2H4v14L14 9l6 6v-4h2v9.007a1 1 0 0 1-.992.993H2.992A.993.993 0 0 1 2 20.007V3.993A1 1 0 0 1 2.992 3M20 17.828l-6-6L6.828 19H20zM8 11a2 2 0 1 1 0-4 2 2 0 0 1 0 4"/>'
    '</svg>'
)

SVG_STEP_FORMAT = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#2a82da" d="M8 6h9v2H8z"/>'
    '<path fill="#2a82da" d="M20 2H6C4.35 2 3 3.35 3 5v14c0 1.65 1.35 3 3 3h15v-2H6c-.55 0-1-.45-1-1s.45-1 1-1h14c.55 0 1-.45 1-1V3c0-.55-.45-1-1-1m-6 14H6c-.35 0-.69.07-1 .18V5c0-.55.45-1 1-1h13v12z"/>'
    '</svg>'
)

SVG_STEP_PENDING = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#4e5555" d="M12 2C6.489 2 2 6.489 2 12s4.489 10 10 10 10-4.489 10-10S17.511 2 12 2m0 2c4.43 0 8 3.57 8 8s-3.57 8-8 8-8-3.57-8-8 3.57-8 8-8m-1 2v6.414l4.293 4.293 1.414-1.414L13 11.586V6z"/>'
    '</svg>'
)

SVG_HOURGLASS = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path id="upper" fill="#888888" d="M7 3h10v4.2L12 12 7 7.2z"/>'
    '<path id="lower" fill="#888888" d="M17 21H7v-4.2l5-4.8 5 4.8z"/>'
    '<path id="frame" fill="#888888" d="M6 2v6h.01L6 8.01 10 12l-4 4 .01.01H6V22h12v-5.99h-.01L18 16l-4-4 4-3.99-.01-.01H18V2zm10 14.5V20H8v-3.5l4-4zm-4-5-4-4V4h8v3.5z"/>'
    '</svg>'
)

SVG_STEP_COMPLETED = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#66bb6a" d="M20.293 5.293 9 16.586l-4.293-4.293-1.414 1.414L9 19.414 21.707 6.707z"/>'
    '</svg>'
)

SVG_STEP_FAILED = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#ef5350" d="M4.707 3.293 3.293 4.707 10.586 12l-7.293 7.293 1.414 1.414L12 13.414l7.293 7.293 1.414-1.414L13.414 12l7.293-7.293-1.414-1.414L12 10.586z"/>'
    '</svg>'
)

SVG_STEP_CANCELLED = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#ef5350" d="M12 1c6.075 0 11 4.925 11 11s-4.925 11-11 11S1 18.075 1 12 5.925 1 12 1M2.5 12a9.5 9.5 0 0 0 9.5 9.5 9.5 9.5 0 0 0 9.5-9.5A9.5 9.5 0 0 0 12 2.5 9.5 9.5 0 0 0 2.5 12m15.75.75H5.75a.75.75 0 0 1 0-1.5h12.5a.75.75 0 0 1 0 1.5"/>'
    '</svg>'
)

SVG_STEP_SKIPPED = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#4e5555" d="M12 1.5C6.202 1.5 1.5 6.202 1.5 12s4.702 10.5 10.5 10.5 10.5-4.702 10.5-10.5S17.798 1.5 12 1.5m0 19.219c-4.814 0-8.719-3.905-8.719-8.719 0-2.086 0.734-4.003 1.957-5.503l12.265 12.265C16.003 19.985 14.086 20.719 12 20.719m6.762-3.216L6.497 5.238C7.997 4.015 9.914 3.281 12 3.281c4.814 0 8.719 3.905 8.719 8.719 0 2.086-0.734 4.003-1.957 5.503"/>'
    '</svg>'
)

SVG_CHECKBOX_CHECKED = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
    '<path fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" d="M3.5 8.5l3.2 3.2 6.3-7"/>'
    '</svg>'
)

SVG_CHECKBOX_INDETERMINATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
    '<rect x="2.5" y="5" width="7" height="2" rx="1" fill="#ffffff"/>'
    '</svg>'
)

SVG_SELECT_ALL = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M4 2a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2zm0 2h12v12H4zm16 2v14H6v2h14a2 2 0 0 0 2-2V6zm-6.707.293L9 10.586 6.707 8.293 5.293 9.707 9 13.414l5.707-5.707z"/>'
    '</svg>'
)

SVG_SELECT_DEFAULT = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M4 2a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2Zm0 2h12v12H4Zm16 2v14H6v2h14a2 2 0 0 0 2-2V6Z"/>'
    '<rect x="6" y="9" width="8" height="2" rx="1" fill="#fff"/>'
    '</svg>'
)

SVG_DESELECT_ALL = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M4 2a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2Zm0 2h12v12H4Zm16 2v14H6v2h14a2 2 0 0 0 2-2V6Z"/>'
    '</svg>'
)

SVG_CACHE_SAVED = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="-3 -3 30 30">'
    '<path fill="#e0e0e0" fill-rule="evenodd" d="M2 12C2 6.485 6.485 2 12 2s10 4.485 10 10-4.485 10-10 10S2 17.515 2 12m1.5 0c0 4.685 3.815 8.5 8.5 8.5s8.5-3.815 8.5-8.5-3.815-8.5-8.5-8.5S3.5 7.315 3.5 12m9.25-5.5v8.47L15.72 12l1.06 1.06-3.895 3.895a1.25 1.25 0 0 1-.885.365c-.32 0-.64-.12-.885-.365L7.22 13.06 8.28 12l2.97 2.97V6.5z"/>'
    '</svg>'
)

SVG_DOWNLOAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<g fill="#fff" fill-rule="evenodd">'
    '<path d="M13 11.15V4a1 1 0 1 0-2 0v7.15L8.78 8.374a1 1 0 1 0-1.56 1.25l4 5a1 1 0 0 0 1.56 0l4-5a1 1 0 1 0-1.56-1.25z"/>'
    '<path d="M9.657 15.874 7.358 13H5a2 2 0 0 0-2 2v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4a2 2 0 0 0-2-2h-2.358l-2.3 2.874a3 3 0 0 1-4.685 0M17 16a1 1 0 1 0 0 2h.01a1 1 0 1 0 0-2z"/>'
    '</g>'
    '</svg>'
)

SVG_CLEAR_CACHE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#e07a72" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" '
    'd="M4 7h16m-10 4v6m4-6v6M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-12M9 7V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3"/>'
    '</svg>'
)

SVG_URL_LOAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.3" '
    'd="m13.125 4.875 6.75 6.75-6.75 6.75m-9-6.75h15.75"/>'
    '</svg>'
)

SVG_URL_CANCEL = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.3" '
    'd="M6 6l12 12m0-12L6 18"/>'
    '</svg>'
)

SVG_URL_GLOBE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<circle cx="12" cy="12" r="9" fill="none" stroke="#888888" stroke-width="1.8"/>'
    '<ellipse cx="12" cy="12" rx="4.5" ry="9" fill="none" stroke="#888888" stroke-width="1.8"/>'
    '<path fill="none" stroke="#888888" stroke-width="1.8" stroke-linecap="round" d="M3.5 12h17"/>'
    '</svg>'
)

SVG_URL_SPINNER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<circle cx="12" cy="12" r="9" fill="none" stroke="#444444" stroke-width="2.2"/>'
    '<path fill="none" stroke="#ffffff" stroke-linecap="round" stroke-width="2.2" '
    'd="M12 3a9 9 0 0 1 9 9"/>'
    '</svg>'
)

SVG_AUTH_USER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" '
    'd="M5 20v-1a7 7 0 0 1 7-7 7 7 0 0 1 7 7v1m-7-8a4 4 0 1 0 0-8 4 4 0 0 0 0 8"/>'
    '</svg>'
)

SVG_BRANCHES = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#888888" d="M15 .2V9h8.8V.2zM22 2v5.2h-5.2V2zm-7.2 17.2a4.6 4.6 0 1 0 9.201-.001 4.6 4.6 0 0 0-9.201.001m7.4 0c0 1.55-1.25 2.8-2.8 2.8s-2.8-1.25-2.8-2.8 1.25-2.8 2.8-2.8 2.8 1.25 2.8 2.8m-7.5-.9v1.8h-2.92v-.003H9.974v-7.791H0v-1.8h9.974V3.7H14.7v1.8h-2.92v12.8z"/>'
    '</svg>'
)

SVG_RESET_ORDER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M14.8 4.6a4.6 4.6 0 1 0 9.201-.001A4.6 4.6 0 0 0 14.8 4.6m7.4 0c0 1.55-1.25 2.8-2.8 2.8s-2.8-1.25-2.8-2.8 1.25-2.8 2.8-2.8 2.8 1.25 2.8 2.8M15 14.8v8.8h8.8v-8.8zm7 1.8v5.2h-5.2v-5.2zM0 7.5a1 1 0 0 1 2 0v1.257a6.66 6.66 0 1 1 .894 9.662.997.997 0 1 1 1.232-1.576A4.667 4.667 0 1 0 2.782 11.2h2.882a1 1 0 0 1 0 2H0z"/>'
    '</svg>'
)

SVG_SEARCH = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#888888" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'd="m20.5 20.5-6.4-6.4M16 9.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Z"/>'
    '</svg>'
)

SVG_RANGE_FILTER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#888888" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'd="M3 8h6m4 0h8M9 5v6M3 16h10m4 0h4M17 13v6"/>'
    '</svg>'
)

SVG_RANGE_FILTER_ACTIVE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#2a82da" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'd="M3 8h6m4 0h8M9 5v6M3 16h10m4 0h4M17 13v6"/>'
    '</svg>'
)

SVG_CHEVRON_DOWN = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#888888" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" '
    'd="m6 9 6 6 6-6"/>'
    '</svg>'
)

SVG_CHEVRON_LEFT = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#888888" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" '
    'd="m15 18-6-6 6-6"/>'
    '</svg>'
)

SVG_CHEVRON_RIGHT = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#888888" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" '
    'd="m9 6 6 6-6 6"/>'
    '</svg>'
)

SVG_MENU = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#fff" stroke-linecap="round" stroke-width="2" '
    'd="M4 6h16M4 12h16M4 18h16"/>'
    '</svg>'
)

SVG_HISTORY = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<g fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="2">'
    '<path d="M3 12a9 9 0 1 0 2.64-6.36L3 8"/>'
    '<path d="M3 3v5h5M12 7v5l4 2"/>'
    '</g>'
    '</svg>'
)

SVG_THEME_SYSTEM = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<g fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5">'
    '<path d="M9.173 14.83a4 4 0 1 1 5.657-5.657"/>'
    '<path d="m11.294 12.707l.174.247a7.5 7.5 0 0 0 8.845 2.492A9 9 0 0 1 5.642 18.36M3 12h1m8-9v1M5.6 5.6l.7.7M3 21L21 3"/>'
    '</g></svg>'
)

SVG_THEME_LIGHT = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" '
    'd="M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0m-5 0h1m8-9v1m8 8h1m-9 8v1M5.6 5.6l.7.7m12.1-.7l-.7.7m0 11.4l.7.7m-12.1-.7l-.7.7"/>'
    '</svg>'
)

SVG_THEME_DARK = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" '
    'd="M12 3h.393a7.5 7.5 0 0 0 7.92 12.446A9 9 0 1 1 12 2.992z"/>'
    '</svg>'
)

SVG_NOVEL_INFO = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M3 6h18v12H3zM2 4a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h20a1 1 0 0 0 1-1V5a1 1 0 0 0-1-1zm11 5h6v2h-6zm5 4h-5v2h5zM6 13h1v3h2v-5H6zm3-5H7v2h2z"/>'
    '</svg>'
)

SVG_BROWSE_FOLDER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M20 18H4V8h16m0-2h-8l-2-2H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2m-6 3h2v4h3l-4 4l-4-4h3Z"/>'
    '</svg>'
)

SVG_BRANCH_SHAPES = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="M24 15H19.09L23.43 22.5H6.97L10.1 17.07A6.75 6.75 0 1 1 10.5 5.64V1.5H24ZM6.75 16.5A5.25 5.25 0 1 0 6.75 6A5.25 5.25 0 1 0 6.75 16.5ZM20.82 21L15.2 11.25L9.57 21ZM22.5 3H12V7.07A6.75 6.75 0 0 1 13.5 11.2L15.2 8.25L18.22 13.5H22.5Z"/>'
    '</svg>'
)

SVG_BRANCH_SHAPES_OFF = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#fff" d="m0 2.8 1.06-1.06 21.2 21.2L21.2 24l-1.5-1.5H6.97l3.13-5.43A6.75 6.75 0 0 1 0 11.25a6.75 6.75 0 0 1 2.91-5.54zm3.98 3.98a5.25 5.25 0 0 0-2.48 4.47 5.25 5.25 0 0 0 9.71 2.77zm8.74 8.74L9.57 21h8.63zM24 15h-4.91l3.63 6.28-4.1-4.1-3.42-5.93-.91 1.59-2.34-2.34a5.25 5.25 0 0 0-4.44-4.44L5.99 4.55a6.75 6.75 0 0 1 4.51 1.02V1.5H24zM22.5 3H12v4.07q.71.88 1.1 1.93t.4 2.2l1.7-2.95 3.02 5.25h4.28z"/>'
    '</svg>'
)

SVG_ABOUT = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<circle cx="12" cy="12" r="9" fill="none" stroke="#fff" stroke-width="2"/>'
    '<line x1="12" y1="11" x2="12" y2="17" stroke="#fff" stroke-width="2" stroke-linecap="round"/>'
    '<circle cx="12" cy="8" r="1.2" fill="#fff"/>'
    '</svg>'
)

SVG_BOOK = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="none" stroke="#888888" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'd="M12 6.25c-1.5-1.35-3.7-2-6.25-2h-2a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h2c2.55 0 4.75.65 6.25 2Zm0 0c1.5-1.35 3.7-2 6.25-2h2a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1h-2c-2.55 0-4.75.65-6.25 2Z"/>'
    '</svg>'
)


THEME_DEPENDENT_SVGS = {
    SVG_SELECT_ALL,
    SVG_SELECT_DEFAULT,
    SVG_DESELECT_ALL,
    SVG_AUTH_USER,
    SVG_BRANCHES,
    SVG_RESET_ORDER,
    SVG_CACHE_SAVED,
    SVG_SEARCH,
    SVG_RANGE_FILTER,
    SVG_RANGE_FILTER_ACTIVE,
    SVG_CHEVRON_DOWN,
    SVG_CHEVRON_LEFT,
    SVG_CHEVRON_RIGHT,
    SVG_URL_LOAD,
    SVG_URL_CANCEL,
    SVG_URL_SPINNER,
    SVG_URL_GLOBE,
    SVG_MENU,
    SVG_HISTORY,
    SVG_THEME_SYSTEM,
    SVG_THEME_LIGHT,
    SVG_THEME_DARK,
    SVG_NOVEL_INFO,
    SVG_BROWSE_FOLDER,
    SVG_STEP_PREPARE,
    SVG_STEP_DOWNLOAD,
    SVG_STEP_IMAGES,
    SVG_STEP_FORMAT,
    SVG_STEP_PENDING,
    SVG_HOURGLASS,
    SVG_STEP_COMPLETED,
    SVG_STEP_FAILED,
    SVG_STEP_CANCELLED,
    SVG_STEP_SKIPPED,
    SVG_BTN_OPEN_FILE,
    SVG_BTN_OPEN_FOLDER,
    SVG_CLEAR_CACHE,
    SVG_BRANCH_SHAPES,
    SVG_BRANCH_SHAPES_OFF,
    SVG_ABOUT,
    SVG_BOOK,
}


def resolve_themed_svg(svg_str: str, tokens: Optional[Any] = None) -> str:
    """Адаптирует SVG под активную тему оформления (светлая/тёмная)."""
    if tokens is None:
        try:
            tokens = get_theme_tokens()
        except Exception:
            return svg_str

    if tokens is None:
        return svg_str

    if svg_str not in THEME_DEPENDENT_SVGS:
        return svg_str

    themed = svg_str
    if svg_str in (
        SVG_SELECT_ALL,
        SVG_SELECT_DEFAULT,
        SVG_DESELECT_ALL,
        SVG_AUTH_USER,
        SVG_RESET_ORDER,
        SVG_URL_LOAD,
        SVG_URL_CANCEL,
        SVG_MENU,
        SVG_HISTORY,
        SVG_THEME_SYSTEM,
        SVG_THEME_LIGHT,
        SVG_THEME_DARK,
        SVG_NOVEL_INFO,
        SVG_BROWSE_FOLDER,
        SVG_BRANCH_SHAPES,
        SVG_ABOUT,
    ):
        themed = themed.replace('fill="#fff"', f'fill="{tokens.text_primary}"')
        themed = themed.replace('fill="#ffffff"', f'fill="{tokens.text_primary}"')
        themed = themed.replace('stroke="#fff"', f'stroke="{tokens.text_primary}"')
        themed = themed.replace('stroke="#ffffff"', f'stroke="{tokens.text_primary}"')
    elif svg_str == SVG_BRANCH_SHAPES_OFF:
        color = tokens.text_muted or tokens.text_secondary or "#888888"
        themed = themed.replace('fill="#fff"', f'fill="{color}"')
        themed = themed.replace('fill="#ffffff"', f'fill="{color}"')
        themed = themed.replace('stroke="#fff"', f'stroke="{color}"')
        themed = themed.replace('stroke="#ffffff"', f'stroke="{color}"')
    elif svg_str == SVG_CACHE_SAVED:
        themed = themed.replace('fill="#e0e0e0"', f'fill="{tokens.text_secondary}"')
    elif svg_str in (
        SVG_SEARCH,
        SVG_URL_GLOBE,
        SVG_HOURGLASS,
        SVG_RANGE_FILTER,
        SVG_CHEVRON_DOWN,
        SVG_CHEVRON_LEFT,
        SVG_CHEVRON_RIGHT,
        SVG_BRANCHES,
        SVG_BOOK,
    ):
        themed = themed.replace('stroke="#888888"', f'stroke="{tokens.text_secondary}"')
        themed = themed.replace('fill="#888888"', f'fill="{tokens.text_secondary}"')
    elif svg_str == SVG_RANGE_FILTER_ACTIVE:
        themed = themed.replace('stroke="#2a82da"', f'stroke="{tokens.accent}"')
    elif svg_str == SVG_URL_SPINNER:
        themed = themed.replace('stroke="#444444"', f'stroke="{tokens.border_control}"')
        themed = themed.replace('stroke="#333333"', f'stroke="{tokens.border_control}"')
        themed = themed.replace('stroke="#ffffff"', f'stroke="{tokens.text_primary}"')
        themed = themed.replace('stroke="#fff"', f'stroke="{tokens.text_primary}"')
    elif svg_str == SVG_BTN_OPEN_FOLDER:
        themed = themed.replace('fill="#fcc419"', f'fill="{tokens.warning}"')
    elif svg_str in (SVG_STEP_PREPARE, SVG_STEP_IMAGES, SVG_STEP_FORMAT, SVG_BTN_OPEN_FILE):
        themed = themed.replace('fill="#2a82da"', f'fill="{tokens.accent}"')
    elif svg_str == SVG_STEP_DOWNLOAD:
        themed = themed.replace('stroke="#2a82da"', f'stroke="{tokens.accent}"')
    elif svg_str in (SVG_STEP_PENDING, SVG_STEP_SKIPPED):
        themed = themed.replace('fill="#4e5555"', f'fill="{tokens.text_disabled}"')
    elif svg_str == SVG_STEP_COMPLETED:
        themed = themed.replace('fill="#66bb6a"', f'fill="{tokens.success}"')
    elif svg_str in (SVG_STEP_FAILED, SVG_STEP_CANCELLED):
        themed = themed.replace('fill="#ef5350"', f'fill="{tokens.error}"')
    elif svg_str == SVG_CLEAR_CACHE:
        themed = themed.replace('stroke="#e07a72"', f'stroke="{tokens.error}"')

    return themed


def _fit_in_rect(renderer: QSvgRenderer, target_rect: QRect | QRectF) -> QRectF:
    """Вписывает SVG в заданную область с сохранением пропорций."""
    if not renderer.isValid():
        return QRectF(target_rect)

    def_size = renderer.defaultSize()
    if def_size.isValid() and def_size.width() > 0 and def_size.height() > 0:
        w = target_rect.width()
        h = target_rect.height()
        if w <= 0 or h <= 0:
            return QRectF(target_rect)

        scaled = def_size.scaled(int(round(w)), int(round(h)), Qt.AspectRatioMode.KeepAspectRatio)
        scaled_w = float(scaled.width())
        scaled_h = float(scaled.height())
        x = target_rect.x() + (w - scaled_w) / 2.0
        y = target_rect.y() + (h - scaled_h) / 2.0
        return QRectF(x, y, scaled_w, scaled_h)

    return QRectF(target_rect)


class SvgIconEngine(QIconEngine):
    """Векторный IconEngine с динамическим рендерингом под любой размер, DPI и активную тему."""

    def __init__(self, svg_str: str, disabled_opacity: float = 0.35):
        super().__init__()
        self._svg_str = svg_str
        self._disabled_opacity = disabled_opacity

    def _get_renderer(self, mode: QIcon.Mode = QIcon.Mode.Normal, state: QIcon.State = QIcon.State.Off) -> QSvgRenderer:
        try:
            tokens = get_theme_tokens()
        except Exception:
            tokens = None

        themed_svg = resolve_themed_svg(self._svg_str, tokens=tokens)

        if mode == QIcon.Mode.Disabled:
            if tokens is not None:
                color = tokens.text_disabled
                themed_svg = themed_svg.replace('fill="#fff"', f'fill="{color}"')
                themed_svg = themed_svg.replace('fill="#ffffff"', f'fill="{color}"')
                themed_svg = themed_svg.replace('stroke="#fff"', f'stroke="{color}"')
                themed_svg = themed_svg.replace('stroke="#ffffff"', f'stroke="{color}"')
                if tokens.text_primary:
                    themed_svg = themed_svg.replace(f'fill="{tokens.text_primary}"', f'fill="{color}"')
                    themed_svg = themed_svg.replace(f'stroke="{tokens.text_primary}"', f'stroke="{color}"')
                if tokens.text_secondary:
                    themed_svg = themed_svg.replace(f'stroke="{tokens.text_secondary}"', f'stroke="{color}"')
                if tokens.text_muted:
                    themed_svg = themed_svg.replace(f'fill="{tokens.text_muted}"', f'fill="{color}"')
                    themed_svg = themed_svg.replace(f'stroke="{tokens.text_muted}"', f'stroke="{color}"')
        elif state == QIcon.State.On:
            if tokens is not None and self._svg_str not in (SVG_BRANCH_SHAPES, SVG_BRANCH_SHAPES_OFF):
                color = tokens.accent
                themed_svg = themed_svg.replace('fill="#fff"', f'fill="{color}"')
                themed_svg = themed_svg.replace('fill="#ffffff"', f'fill="{color}"')
                themed_svg = themed_svg.replace('stroke="#fff"', f'stroke="{color}"')
                themed_svg = themed_svg.replace('stroke="#ffffff"', f'stroke="{color}"')
                if tokens.text_primary:
                    themed_svg = themed_svg.replace(f'fill="{tokens.text_primary}"', f'fill="{color}"')
                    themed_svg = themed_svg.replace(f'stroke="{tokens.text_primary}"', f'stroke="{color}"')
        return QSvgRenderer(QByteArray(themed_svg.encode("utf-8")))

    def actualSize(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QSize:
        if size.isEmpty() or size.width() <= 0 or size.height() <= 0:
            return QSize(0, 0)
        renderer = self._get_renderer(mode, state)
        if renderer.isValid():
            default_size = renderer.defaultSize()
            if default_size.isValid() and not default_size.isEmpty():
                return default_size.scaled(size, Qt.AspectRatioMode.KeepAspectRatio)
        return size

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        renderer = self._get_renderer(mode, state)
        if not renderer.isValid():
            return

        target_rect = _fit_in_rect(renderer, rect)
        renderer.render(painter, target_rect)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        if size.isEmpty() or size.width() <= 0 or size.height() <= 0:
            return QPixmap()

        image = QImage(size.width(), size.height(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)

        painter = QPainter(image)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()

        return QPixmap.fromImage(image)

    def clone(self) -> QIconEngine:
        return SvgIconEngine(self._svg_str, disabled_opacity=self._disabled_opacity)


MAX_CACHE_SIZE = 128
_PIXMAP_CACHE: OrderedDict[Tuple[str, int, int, float], QPixmap] = OrderedDict()
_ICON_CACHE: OrderedDict[Any, QIcon] = OrderedDict()


def _get_current_dpr(explicit_dpr: Optional[float] = None) -> float:
    """Определение коэффициента масштабирования экрана для текущего окна."""
    if explicit_dpr is not None and explicit_dpr > 0:
        return float(explicit_dpr)

    app = QGuiApplication.instance()
    if app:
        focus_win = app.focusWindow()
        if focus_win and focus_win.screen():
            return max(1.0, float(focus_win.screen().devicePixelRatio()))

        screen = app.primaryScreen()
        if screen:
            return max(1.0, float(screen.devicePixelRatio()))

    return 2.0


def get_svg_pixmap(
    svg_str: str,
    width: int = 24,
    height: int = 24,
    dpr: Optional[float] = None,
) -> QPixmap:
    """Создание и кэширование QPixmap из SVG-строки с учётом масштаба экрана и темы."""
    if width <= 0 or height <= 0:
        return QPixmap()

    themed_svg = resolve_themed_svg(svg_str)
    effective_dpr = _get_current_dpr(dpr)
    cache_key = (themed_svg, width, height, effective_dpr)
    if cache_key in _PIXMAP_CACHE:
        _PIXMAP_CACHE.move_to_end(cache_key)
        return _PIXMAP_CACHE[cache_key]

    renderer = QSvgRenderer(QByteArray(themed_svg.encode("utf-8")))
    if not renderer.isValid():
        pixmap = QPixmap()
        if len(_PIXMAP_CACHE) >= MAX_CACHE_SIZE:
            _PIXMAP_CACHE.popitem(last=False)
        _PIXMAP_CACHE[cache_key] = pixmap
        return pixmap

    phys_width = max(1, int(round(width * effective_dpr)))
    phys_height = max(1, int(round(height * effective_dpr)))

    image = QImage(phys_width, phys_height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    target_rect = _fit_in_rect(renderer, QRectF(0, 0, float(phys_width), float(phys_height)))
    renderer.render(painter, target_rect)
    painter.end()

    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(effective_dpr)

    if len(_PIXMAP_CACHE) >= MAX_CACHE_SIZE:
        _PIXMAP_CACHE.popitem(last=False)
    _PIXMAP_CACHE[cache_key] = pixmap
    return pixmap


def get_svg_icon(svg_str: str, disabled_opacity: float = 0.35) -> QIcon:
    """Создание и кэширование QIcon с учётом темы из SVG-строки."""
    cache_key = svg_str if disabled_opacity == 0.35 else (svg_str, disabled_opacity)
    if cache_key in _ICON_CACHE:
        _ICON_CACHE.move_to_end(cache_key)
        return _ICON_CACHE[cache_key]

    icon = QIcon(SvgIconEngine(svg_str, disabled_opacity=disabled_opacity))
    if len(_ICON_CACHE) >= MAX_CACHE_SIZE:
        _ICON_CACHE.popitem(last=False)
    _ICON_CACHE[cache_key] = icon
    return icon


def clear_resources_cache() -> None:
    """Очистка всех внутренних кэшей QPixmap и QIcon."""
    _PIXMAP_CACHE.clear()
    _ICON_CACHE.clear()
