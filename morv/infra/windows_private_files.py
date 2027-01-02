"""Native Windows ACL protection for explicitly owned application storage."""
import ctypes
import os
import threading
from contextlib import contextmanager
from ctypes import wintypes as wt
from functools import lru_cache
from pathlib import Path

_PTR = ctypes.c_void_p
_HANDLE_PTR = ctypes.POINTER(wt.HANDLE)
_PTR_PTR = ctypes.POINTER(_PTR)
_DWORD_PTR = ctypes.POINTER(wt.DWORD)
_INVALID = _PTR(-1).value
_READ_CONTROL = 0x00020000
_WRITE_DAC = 0x00040000
_READ_ATTRIBUTES = 0x80
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_CREATE_NEW = 1
_SHARE_ALL = 7
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_OWNER_SECURITY_INFORMATION = 1
_DACL_SECURITY_INFORMATION = 4
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_SE_DACL_PROTECTED = 0x1000


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", wt.DWORD), ("descriptor", _PTR), ("inherit", wt.BOOL)]


class _FileInformation(ctypes.Structure):
    _fields_ = [("attributes", wt.DWORD), ("created", wt.FILETIME), ("accessed", wt.FILETIME),
                ("written", wt.FILETIME), ("volume", wt.DWORD), ("size_high", wt.DWORD),
                ("size_low", wt.DWORD), ("links", wt.DWORD), ("index_high", wt.DWORD),
                ("index_low", wt.DWORD)]


def _function(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


class _Windows:
    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        security = ctypes.WinDLL("advapi32", use_last_error=True)
        self.process = _function(kernel, "GetCurrentProcess", wt.HANDLE)
        self.close = _function(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
        self.free = _function(kernel, "LocalFree", _PTR, _PTR)
        self.create_file = _function(kernel, "CreateFileW", wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD,
                                     ctypes.POINTER(_SecurityAttributes), wt.DWORD, wt.DWORD, wt.HANDLE)
        self.create_directory = _function(kernel, "CreateDirectoryW", wt.BOOL, wt.LPCWSTR,
                                          ctypes.POINTER(_SecurityAttributes))
        self.file_info = _function(kernel, "GetFileInformationByHandle", wt.BOOL, wt.HANDLE,
                                   ctypes.POINTER(_FileInformation))
        self.open_token = _function(security, "OpenProcessToken", wt.BOOL, wt.HANDLE, wt.DWORD, _HANDLE_PTR)
        self.token_info = _function(security, "GetTokenInformation", wt.BOOL, wt.HANDLE, ctypes.c_int,
                                    _PTR, wt.DWORD, _DWORD_PTR)
        self.set_info = _function(security, "SetTokenInformation", wt.BOOL, wt.HANDLE, ctypes.c_int, _PTR, wt.DWORD)
        self.sid_string = _function(security, "ConvertSidToStringSidW", wt.BOOL, _PTR, _PTR_PTR)
        self.convert = _function(security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", wt.BOOL,
                                 wt.LPCWSTR, wt.DWORD, _PTR_PTR, _DWORD_PTR)
        self.get_security = _function(security, "GetSecurityInfo", wt.DWORD, wt.HANDLE, ctypes.c_int,
                                      wt.DWORD, _PTR_PTR, _PTR, _PTR_PTR, _PTR, _PTR_PTR)
        self.set_security = _function(security, "SetSecurityInfo", wt.DWORD, wt.HANDLE, ctypes.c_int,
                                      wt.DWORD, _PTR, _PTR, _PTR, _PTR)
        self.get_dacl = _function(security, "GetSecurityDescriptorDacl", wt.BOOL, _PTR,
                                  ctypes.POINTER(wt.BOOL), _PTR_PTR, ctypes.POINTER(wt.BOOL))
        self.get_control = _function(security, "GetSecurityDescriptorControl", wt.BOOL, _PTR,
                                     ctypes.POINTER(wt.WORD), _DWORD_PTR)
        self.get_ace = _function(security, "GetAce", wt.BOOL, _PTR, wt.DWORD, _PTR_PTR)

    def sid_text(self, sid):
        if not sid:
            raise PermissionError("تعذّر تحديد مالك ملف البيانات")
        out = _PTR()
        _check(self.sid_string(sid, ctypes.byref(out)))
        try:
            return ctypes.wstring_at(out)
        finally:
            self.free(out)

    def token_sid(self, token, kind):
        size = wt.DWORD()
        self.token_info(token, kind, None, 0, ctypes.byref(size))
        if not size.value:
            raise ctypes.WinError(ctypes.get_last_error())
        data = ctypes.create_string_buffer(size.value)
        _check(self.token_info(token, kind, data, size, ctypes.byref(size)))
        return self.sid_text(ctypes.cast(data, _PTR_PTR)[0])


def _check(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def _status(code):
    if code:
        raise ctypes.WinError(code)


@lru_cache(maxsize=1)
def _api():
    return _Windows()


_owner_lock = threading.Lock()


@contextmanager
def _token(access=8):
    api = _api()
    handle = wt.HANDLE()
    _check(api.open_token(api.process(), access, ctypes.byref(handle)))
    try:
        yield handle
    finally:
        api.close(handle)


def _identity():
    with _token() as token:
        return _api().token_sid(token, 1), _api().token_sid(token, 4)


@lru_cache(maxsize=1)
def _creation_identity():
    # Keep the original admission boundary for legacy files. Never grant a group by name.
    api = _api()
    user, original = _identity()
    if original != user:
        with _token(0x88) as token:
            size = wt.DWORD()
            api.token_info(token, 1, None, 0, ctypes.byref(size))
            data = ctypes.create_string_buffer(size.value)
            _check(api.token_info(token, 1, data, size, ctypes.byref(size)))
            # TOKEN_USER and TOKEN_OWNER both start with a PSID. Keep the buffer alive.
            _check(api.set_info(token, 4, data, ctypes.sizeof(_PTR)))
    with _token() as token:
        elevated, size = wt.DWORD(), wt.DWORD()
        _check(api.token_info(token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(size)))
        if api.token_sid(token, 4) != user:
            raise PermissionError("تعذّر تثبيت مالك الملفات الجديدة")
    return user, original, elevated.value


def initialize_owner():
    with _owner_lock:
        user, original, elevated = _creation_identity()
    return f"user={user} original_owner={original} new_owner={user} elevated={elevated}"


@contextmanager
def _descriptor(directory):
    api = _api()
    initialize_owner()
    user = _creation_identity()[0]
    inherit = "OICI" if directory else ""
    sddl = f"D:P(A;{inherit};FA;;;{user})(A;{inherit};FA;;;SY)"
    descriptor = _PTR()
    _check(api.convert(sddl, 1, ctypes.byref(descriptor), None))
    try:
        yield descriptor
    finally:
        api.free(descriptor)


def _dacl(descriptor):
    present, defaulted, acl = wt.BOOL(), wt.BOOL(), _PTR()
    _check(_api().get_dacl(descriptor, ctypes.byref(present), ctypes.byref(acl), ctypes.byref(defaulted)))
    if not present.value or not acl.value:
        raise PermissionError("تعذّر التحقق من صلاحيات ملف البيانات")
    return acl


def _aces(acl):
    if not acl or not acl.value:
        return None
    # ACL header: revision, padding, size, ACE count, padding.
    count = wt.WORD.from_address(acl.value + 4).value
    entries = []
    for i in range(count):
        ace = _PTR()
        _check(_api().get_ace(acl, i, ctypes.byref(ace)))
        size = wt.WORD.from_address(ace.value + 2).value
        entries.append(ctypes.string_at(ace, size))
    return sorted(entries)


@contextmanager
def _security(handle):
    api = _api()
    owner, acl, descriptor = _PTR(), _PTR(), _PTR()
    _status(api.get_security(handle, 1, _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
                             ctypes.byref(owner), None, ctypes.byref(acl), None, ctypes.byref(descriptor)))
    try:
        control, revision = wt.WORD(), wt.DWORD()
        _check(api.get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)))
        yield api.sid_text(owner), acl, bool(control.value & _SE_DACL_PROTECTED)
    finally:
        api.free(descriptor)


def _ensure(handle, descriptor, path, *, directory=False):
    api = _api()
    info = _FileInformation()
    _check(api.file_info(handle, ctypes.byref(info)))
    is_directory = bool(info.attributes & _FILE_ATTRIBUTE_DIRECTORY)
    if (info.attributes & _FILE_ATTRIBUTE_REPARSE_POINT or is_directory != directory
            or (not directory and info.links != 1)):
        raise PermissionError(f"مسار البيانات رابط أو ليس من النوع المتوقع — {Path(path).name}")
    with _security(handle) as (owner, acl, protected):
        if owner not in _creation_identity()[:2]:
            import logging
            logging.getLogger("morv").error("ownership refused file=%s owner=%s %s", Path(path).name,
                                           owner, initialize_owner())
            raise PermissionError(f"مسار البيانات ليس ملكًا لمستخدم البرنامج — {Path(path).name} (SID {owner})")
        if descriptor is None:
            return
        desired = _dacl(descriptor)
        expected = _aces(desired)
        if protected and _aces(acl) == expected:
            return
    _status(api.set_security(handle, 1, _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                             None, None, desired, None))
    with _security(handle) as (_, acl, protected):
        if not protected or _aces(acl) != expected:
            raise PermissionError("نظام الملفات لا يحفظ صلاحيات البيانات الخاصة")


def _open(path, disposition, descriptor=None, *, directory=False, writing=False, inspect=False):
    api = _api()
    access = _READ_CONTROL | _READ_ATTRIBUTES | (0 if inspect else _WRITE_DAC)
    if writing:
        access |= _GENERIC_WRITE
    flags = _OPEN_REPARSE_POINT | (_BACKUP_SEMANTICS if directory else 0)
    attributes = None
    if descriptor is not None:
        sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor.value, False)
        attributes = ctypes.byref(sa)
    handle = api.create_file(str(path), access, _SHARE_ALL, attributes, disposition, flags, None)
    if handle == _INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def inspect_existing(path, *, directory=False):
    initialize_owner()
    try:
        handle = _open(path, _OPEN_EXISTING, directory=directory, inspect=True)
    except OSError as error:
        if error.winerror in (2, 3):
            return False
        error.filename = str(path)
        raise
    try:
        _ensure(handle, None, path, directory=directory)
    finally:
        _api().close(handle)
    return True


def directory(path):
    initialize_owner()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    api = _api()
    with _descriptor(True) as descriptor:
        sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor.value, False)
        if not api.create_directory(str(path), ctypes.byref(sa)):
            error = ctypes.get_last_error()
            if error != 183:  # ERROR_ALREADY_EXISTS
                raise ctypes.WinError(error)
        handle = _open(path, _OPEN_EXISTING, directory=True)
        try:
            _ensure(handle, descriptor, path, directory=True)
        finally:
            api.close(handle)
    return path


def restrict_existing(path):
    api = _api()
    with _descriptor(False) as descriptor:
        try:
            handle = _open(path, _OPEN_EXISTING)
        except OSError as error:
            if error.winerror in (2, 3):
                return False
            raise
        try:
            _ensure(handle, descriptor, path)
        finally:
            api.close(handle)
    return True


def _reserve(path, *, writing=False):
    api = _api()
    with _descriptor(False) as descriptor:
        try:
            handle = _open(path, _CREATE_NEW, descriptor, writing=True)
        except OSError as error:
            if error.winerror not in (80, 183):
                raise
            handle = _open(path, _OPEN_EXISTING, writing=writing)
        try:
            _ensure(handle, descriptor, path)
        except BaseException:
            api.close(handle)
            raise
    return handle


def prepare_database(path):
    handle = _reserve(path)
    _api().close(handle)
    for suffix in ("-wal", "-shm", "-journal"):
        restrict_existing(str(path) + suffix)


def output_opener(path, flags):
    # No truncation or plaintext write until the handle's DACL and identity have passed.
    import msvcrt

    handle = _reserve(path, writing=True)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        _api().close(handle)
        raise
    try:
        if flags & os.O_TRUNC:
            os.ftruncate(fd, 0)
        return fd
    except BaseException:
        os.close(fd)
        raise
