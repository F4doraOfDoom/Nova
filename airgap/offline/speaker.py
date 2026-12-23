"""Bind output mute to the active Windows console and multimedia render endpoint."""

import ctypes as c
import sys
from contextlib import ExitStack
from uuid import UUID

from . import UserError

_P = c.c_void_p
_INT = c.c_int32  # HRESULT and BOOL stay 32-bit on x64.
_DWORD = c.c_uint32
_OUT = c.POINTER(_P)


def _guid(value):
    return (_DWORD * 4).from_buffer_copy(UUID(value).bytes_le)


_DEVICE_ENUMERATOR = _guid("bcde0395-e52f-467c-8e3d-c4579291692e")
_IID_ENUMERATOR = _guid("a95664d2-9614-4f35-a746-de8db63617e6")
_IID_VOLUME = _guid("5cdf2c82-841e-4546-9722-0cf74078229a")
_UNAVAILABLE = "Check the default Windows audio output and try again."
_CHANGED = "The default audio output changed. Review the output and try again."
_UNVERIFIED = "Could not verify mute. Check the audio output in Windows."


def _ole():
    if sys.platform != "win32":
        raise UserError("Audio output control requires Windows.")
    dll = c.WinDLL("ole32.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    for fn, result, args in (
        (dll.CoInitializeEx, _INT, [_P, _DWORD]),
        (dll.CoUninitialize, None, []),
        (dll.CoCreateInstance, _INT, [_P, _P, _DWORD, _P, _OUT]),
        (dll.CoTaskMemFree, None, [_P]),
    ):
        fn.restype, fn.argtypes = result, args
    return dll


def _method(obj, index, *types):
    table = c.cast(obj, c.POINTER(c.POINTER(_P)))[0]
    if not table or not table[index]:
        raise UserError(_UNAVAILABLE)
    return c.WINFUNCTYPE(_INT, _P, *types)(table[index])


def _acquire(stack, call, *args):
    obj = _P()
    if call(*args, c.byref(obj)) != 0 or not obj:
        raise UserError(_UNAVAILABLE)
    stack.callback(_method(obj, 2), obj)  # IUnknown.Release
    return obj


def _device_id(ole, device):
    state = _DWORD()
    if _method(device, 6, c.POINTER(_DWORD))(device, c.byref(state)) != 0 or state.value != 1:
        raise UserError(_UNAVAILABLE)
    address = _P()
    if _method(device, 5, _OUT)(device, c.byref(address)) != 0 or not address:
        raise UserError(_UNAVAILABLE)
    try:
        identity = c.wstring_at(address)
        if not identity.strip():
            raise UserError(_UNAVAILABLE)
        return identity  # The ID is opaque. Never parse, normalize or case-fold it.
    finally:
        ole.CoTaskMemFree(address)


def _default(stack, ole, enumerator):
    get = _method(enumerator, 4, _INT, _INT, _OUT)
    console = _acquire(stack, get, enumerator, 0, 0)  # eRender, eConsole
    identity = _device_id(ole, console)
    media = _acquire(stack, get, enumerator, 0, 1)  # eRender, eMultimedia
    if _device_id(ole, media) != identity:
        raise UserError("Choose one default output for system and media audio in Windows.")
    return console, identity


def _check(cancel):
    if cancel.is_set() is not False:
        raise UserError("Stopped.")


def _request(expected=None, mute=None, cancel=None):
    committing = False
    try:
        if expected is not None:
            _check(cancel)
        with ExitStack() as stack:
            ole = _ole()
            result = ole.CoInitializeEx(None, 0)
            if result & 0xFFFFFFFF == 0x80010106:  # RPC_E_CHANGED_MODE on an existing STA
                result = ole.CoInitializeEx(None, 2)
            if result not in (0, 1):
                raise UserError(_UNAVAILABLE)
            stack.callback(ole.CoUninitialize)
            enum = _acquire(stack, ole.CoCreateInstance, _DEVICE_ENUMERATOR, None, 1, _IID_ENUMERATOR)
            device, identity = _default(stack, ole, enum)
            if expected is None:
                return identity
            if identity != expected:
                raise UserError(_CHANGED)

            activate = _method(device, 3, _P, _DWORD, _P, _OUT)
            volume = _acquire(stack, activate, device, _IID_VOLUME, 23, None)  # CLSCTX_ALL
            write = _method(volume, 14, _INT, _P)
            read = _method(volume, 15, c.POINTER(_INT))
            if _default(stack, ole, enum)[1] != identity:
                raise UserError(_CHANGED)
            _check(cancel)
            # Bind the write to the original object even if defaults race this call.
            committing = True
            if write(volume, int(mute), None) not in (0, 1):  # S_FALSE means already set.
                raise UserError(_UNVERIFIED)
            state = _INT(-1)
            if read(volume, c.byref(state)) != 0 or state.value != int(mute):
                raise UserError(_UNVERIFIED)
            if _default(stack, ole, enum)[1] != identity:
                raise UserError(_UNVERIFIED)
    except Exception as exc:
        if committing:
            raise UserError(_UNVERIFIED) from None
        if isinstance(exc, UserError):
            raise
        raise UserError(_UNAVAILABLE) from None


def endpoint() -> str:
    """Snapshot the opaque ID of the unambiguous default output."""
    return _request()


def set_mute(endpoint_id: str, mute: bool, cancel) -> None:
    """Set and check one reviewed endpoint. Never toggle, retry or redirect."""
    if type(endpoint_id) is not str or not endpoint_id.strip() or "\0" in endpoint_id or type(mute) is not bool:
        raise UserError(_UNAVAILABLE)
    _request(endpoint_id, mute, cancel)
