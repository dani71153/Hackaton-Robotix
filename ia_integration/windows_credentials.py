"""Almacén de credenciales genéricas del usuario en Windows."""

import ctypes as ct
from ctypes import wintypes as win
import hashlib


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class Credential(ct.Structure):
    _fields_ = [('Flags',win.DWORD),('Type',win.DWORD),('TargetName',win.LPWSTR),
                ('Comment',win.LPWSTR),('LastWritten',win.FILETIME),('CredentialBlobSize',win.DWORD),
                ('CredentialBlob',ct.POINTER(ct.c_ubyte)),('Persist',win.DWORD),
                ('AttributeCount',win.DWORD),('Attributes',ct.c_void_p),
                ('TargetAlias',win.LPWSTR),('UserName',win.LPWSTR)]


class WindowsVault:
    def __init__(self):
        library = ct.WinDLL('advapi32',use_last_error=True)
        credential_ptr = ct.POINTER(Credential)
        self.read = library.CredReadW
        self.read.argtypes = (win.LPCWSTR,win.DWORD,win.DWORD,ct.POINTER(credential_ptr))
        self.read.restype = win.BOOL
        self.write = library.CredWriteW
        self.write.argtypes = (credential_ptr,win.DWORD)
        self.write.restype = win.BOOL
        self.free = library.CredFree
        self.free.argtypes = (ct.c_void_p,)
        self.free.restype = None

    @staticmethod
    def target(service, username):
        digest = hashlib.sha256(f'{service}\0{username}'.encode('utf-8')).hexdigest()
        return 'Robotix.Review/'+digest

    def get_password(self, service, username):
        pointer = ct.POINTER(Credential)()
        if not self.read(self.target(service,username),CRED_TYPE_GENERIC,0,ct.byref(pointer)):
            error = ct.get_last_error()
            if error==ERROR_NOT_FOUND:
                return None
            raise ct.WinError(error)
        try:
            value = pointer.contents
            return ct.string_at(value.CredentialBlob,value.CredentialBlobSize).decode('utf-16-le')
        finally:
            self.free(pointer)

    def set_password(self, service, username, key):
        payload = key.encode('utf-16-le')
        if len(payload)>2560:
            raise ValueError('La clave supera el límite del Administrador de credenciales.')
        blob = (ct.c_ubyte*len(payload)).from_buffer_copy(payload)
        try:
            credential = Credential(Type=CRED_TYPE_GENERIC,TargetName=self.target(service,username),
                                    CredentialBlobSize=len(payload),CredentialBlob=blob,
                                    Persist=CRED_PERSIST_LOCAL_MACHINE,UserName=username)
            if not self.write(ct.byref(credential),0):
                raise ct.WinError(ct.get_last_error())
        finally:
            ct.memset(blob,0,len(payload))
