"""Identifiants proteges par Windows DPAPI, dans le dossier prive de Sublime."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path

from django.conf import settings


def protect(data, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('La connexion automatique est disponible dans la version Windows.')

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        success = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    else:
        # Protection machine : le serveur tourne sous SYSTEM apres redemarrage.
        success = crypt.CryptProtectData(ctypes.byref(source), None, None, None, None, 5, ctypes.byref(result))
    if not success:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


def credential_path():
    return Path(settings.SYNC_CREDENTIAL_FILE)


def save_credentials(username, password):
    path = credential_path()
    encrypted = protect(json.dumps({'username': username, 'password': password}).encode())
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(encrypted)
    os.replace(temporary, path)


def load_credentials():
    path = credential_path()
    if not path.exists():
        return None
    return json.loads(protect(path.read_bytes(), decrypt=True))
