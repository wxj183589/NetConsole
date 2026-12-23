"""Bounded user-selected SFTP browsing/download over existing native SSH channel."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import posixpath
import stat
import unicodedata

MAX_DIRECTORY_ENTRIES = 1000
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024
MAX_REMOTE_PATH = 4096
_CHUNK = 64 * 1024


def _safe_text(value):
    if type(value) is not str or not value or len(value.encode("utf-8")) > MAX_REMOTE_PATH or any(unicodedata.category(c) in {"Cc","Cf"} or c=="\\" for c in value):
        raise ValueError("invalid remote SFTP path")
    return value


def _contained(root,path):
    return posixpath.commonpath((root,path))==root


def _canonical_absolute(value):
    value=_safe_text(value)
    if not value.startswith("/") or value.startswith("//") or posixpath.normpath(value)!=value:
        raise ValueError("invalid canonical remote path")
    return value


@dataclass(frozen=True,slots=True)
class NativeSftpDownload:
    data:bytes
    sha256:str


class NativeSftpBrowser:
    """The server may only be accessed through the already approved SSH owner."""

    def __init__(self,sftp):
        self._sftp=sftp
        self.root=_canonical_absolute(sftp.normalize("."))

    def _path(self,path):
        if path=="":
            return self.root
        value=_canonical_absolute(path)
        if not _contained(self.root,value):
            raise PermissionError("remote path outside SFTP session root")
        resolved=_canonical_absolute(self._sftp.normalize(value))
        if resolved!=value or not _contained(self.root,resolved):
            raise PermissionError("remote path redirected outside exact selection")
        return resolved

    def list(self,path=""):
        selected=self._path(path)
        if not stat.S_ISDIR(self._sftp.lstat(selected).st_mode):
            raise ValueError("remote SFTP selection is not a directory")
        items=[]
        for row in self._sftp.listdir_iter(selected,read_aheads=2):
            if len(items)>=MAX_DIRECTORY_ENTRIES:
                raise ValueError("remote SFTP directory exceeds bounded listing")
            name=_safe_text(row.filename)
            if name in {".",".."} or "/" in name:
                raise ValueError("invalid remote SFTP entry name")
            mode=row.st_mode
            if type(mode) is not int:
                raise ValueError("remote SFTP entry type unavailable")
            is_dir=stat.S_ISDIR(mode)
            is_file=stat.S_ISREG(mode)
            size=row.st_size
            if is_file and (type(size) is not int or size<0):
                raise ValueError("remote SFTP file size unavailable")
            stamp=row.st_mtime
            mtime=datetime.fromtimestamp(stamp,timezone.utc).isoformat() if type(stamp) is int and 0<=stamp<=253402300799 else None
            items.append({"name":name,"remote_path":posixpath.join(selected,name),"is_dir":is_dir,
                          "file_type":"directory" if is_dir else "file" if is_file else "unsupported",
                          "size":size if is_file else None,"modified_time":mtime,"permissions":stat.filemode(mode)})
        return {"root_path":self.root,"path":selected,"items":items}

    @staticmethod
    def _version(value):
        return value.st_mode,value.st_size,value.st_mtime

    def download(self,path,stop):
        selected=self._path(path)
        before=self._sftp.lstat(selected)
        if (not stat.S_ISREG(before.st_mode) or type(before.st_size) is not int
                or not 0<=before.st_size<=MAX_DOWNLOAD_BYTES):
            raise ValueError("remote SFTP file type or size unavailable")
        data=bytearray()
        digest=sha256()
        with self._sftp.open(selected,"rb") as source:
            if self._version(source.stat())!=self._version(before):
                raise ValueError("remote SFTP file changed before read")
            while len(data)<before.st_size:
                if stop.is_set():
                    raise InterruptedError("native SFTP download stopped")
                chunk=source.read(min(_CHUNK,before.st_size-len(data)))
                if type(chunk) is not bytes or not chunk or len(chunk)>before.st_size-len(data):
                    raise ValueError("remote SFTP file read incomplete or oversized")
                data.extend(chunk);digest.update(chunk)
            if source.read(1) or self._version(source.stat())!=self._version(before):
                raise ValueError("remote SFTP file changed during read")
        if self._path(path)!=selected or self._version(self._sftp.lstat(selected))!=self._version(before) or stop.is_set():
            raise ValueError("remote SFTP file changed or owner stopped")
        return NativeSftpDownload(bytes(data),digest.hexdigest())
