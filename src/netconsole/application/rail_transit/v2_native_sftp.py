"""Bounded user-selected SFTP browsing/download over existing native SSH channel."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import errno
import posixpath
import stat
import unicodedata

MAX_DIRECTORY_ENTRIES = 1000
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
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


class NativeSftpUploadUnconfirmed(RuntimeError):
    """Exclusive creation began; preserve any partial new remote file."""


class NativeSftpDirectoryUnconfirmed(RuntimeError):
    """Remote mkdir acknowledgement/readback uncertain; do not clean or retry."""


class NativeSftpRenameUnconfirmed(RuntimeError):
    """Remote rename acknowledgement/readback uncertain; never retry automatically."""


class NativeSftpDeleteUnconfirmed(RuntimeError):
    """Remote REMOVE acknowledgement/readback uncertain; never retry."""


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


    def upload_target(self,directory,name):
        if not directory:
            raise ValueError("explicit remote upload directory required")
        parent=self._path(directory)
        if not stat.S_ISDIR(self._sftp.lstat(parent).st_mode):
            raise ValueError("remote SFTP upload target is not a directory")
        name=_safe_text(name)
        if name in {".",".."} or "/" in name or name.startswith(".") or len(name.encode("utf-8"))>255:
            raise ValueError("invalid remote upload file name")
        target=_canonical_absolute(posixpath.join(parent,name))
        try:
            self._sftp.lstat(target)
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                raise
        else:
            raise FileExistsError("remote upload destination already exists")
        return target

    def _mutation_version(self,selected):
        version=self._version(self._sftp.lstat(selected))
        mode,size,mtime=version
        if not all(type(value) is int for value in version) or not stat.S_ISREG(mode) or size<0 or mtime<0:
            raise PermissionError("remote regular file version unavailable")
        return version

    def delete_target(self,source):
        selected=self._path(source)
        version=self._mutation_version(selected)
        if not callable(getattr(self._sftp,"remove",None)):
            raise PermissionError("only a regular remote file may be removed")
        return selected,version

    def delete_file(self,source,expected,stop):
        """Single standard SFTP REMOVE only; no directory, recursive or shell action."""
        if stop.is_set() or self.delete_target(source)!=expected:
            raise PermissionError("remote delete selection changed")
        selected,_=expected
        if stop.is_set():raise InterruptedError("remote delete stopped")
        try:
            self._sftp.remove(selected)
            if stop.is_set() or self._path(posixpath.dirname(selected))!=posixpath.dirname(selected):
                raise RuntimeError("remote delete readback unconfirmed")
            try:
                self._sftp.lstat(selected)
            except OSError as exc:
                if exc.errno!=errno.ENOENT:raise
            else:
                raise RuntimeError("remote file still exists")
            return {"status":"deleted","remote_path":selected}
        except BaseException:
            raise NativeSftpDeleteUnconfirmed("remote delete acknowledgement or readback unconfirmed") from None

    def rename_target(self,source,name):
        selected=self._path(source)
        version=self._mutation_version(selected)
        target=self.upload_target(posixpath.dirname(selected),name)
        if not callable(getattr(self._sftp,"rename",None)):
            raise PermissionError("standard SFTP rename unavailable")
        return selected,target,version

    def rename_file(self,source,name,expected,stop):
        """Standard SFTP RENAME requires a nonexistent destination; never POSIX overwrite."""
        if stop.is_set() or self.rename_target(source,name)!=expected:
            raise PermissionError("remote rename selection changed")
        selected,target,version=expected
        if stop.is_set():
            raise InterruptedError("remote rename stopped")
        acknowledged=False
        try:
            self._sftp.rename(selected,target)  # SSH_FXP_RENAME, not posix_rename.
            acknowledged=True
            if stop.is_set() or self._path(target)!=target or self._mutation_version(target)!=version:
                raise RuntimeError("remote rename readback unconfirmed")
            try:
                self._sftp.lstat(selected)
            except OSError as exc:
                if exc.errno!=errno.ENOENT:raise
            else:
                raise RuntimeError("original remote path still exists")
            return {"status":"renamed","remote_path":target}
        except BaseException as exc:
            if not acknowledged and isinstance(exc,OSError) and exc.errno==errno.EEXIST:
                raise FileExistsError("remote rename destination already exists") from None
            raise NativeSftpRenameUnconfirmed("remote rename acknowledgement or readback unconfirmed") from None

    def create_directory(self,directory,name,stop):
        """Exact CREATE_NEW mkdir operation; no recursive creation/rename/delete."""
        if stop.is_set():raise InterruptedError("native SFTP mkdir stopped before creation")
        target=self.upload_target(directory,name)
        parent=posixpath.dirname(target)
        original=self._sftp.lstat(parent)
        if not stat.S_ISDIR(original.st_mode) or self._path(parent)!=parent or stop.is_set():
            raise PermissionError("remote directory scope changed")
        acknowledged=False
        try:
            # SFTP MKDIR never opens or replaces an existing path; server must
            # acknowledge creation. Only one child of the selected parent.
            self._sftp.mkdir(target,mode=0o700)
            acknowledged=True
            if stop.is_set() or self._path(parent)!=parent or self._path(target)!=target or not stat.S_ISDIR(self._sftp.lstat(target).st_mode):
                raise RuntimeError("remote mkdir readback unconfirmed")
            return {"status":"created","remote_path":target}
        except BaseException as exc:
            if not acknowledged and isinstance(exc,OSError) and exc.errno==errno.EEXIST:
                raise FileExistsError("remote directory already exists") from None
            # Generic SFTP failure or disconnection can follow successful
            # remote mutation. Never delete or auto-repeat an uncertain mkdir.
            raise NativeSftpDirectoryUnconfirmed("remote directory creation unconfirmed") from None


    def upload(self,directory,name,data,expected_digest,stop):
        """Exclusive new remote file only, followed by independently read digest.

        Existing output is never opened for write, and failures never delete
        or rename any remote path. Incomplete new files are reported explicitly.
        """
        if type(data) is not bytes or not 0<=len(data)<=MAX_UPLOAD_BYTES or sha256(data).hexdigest()!=expected_digest:
            raise ValueError("local upload digest or length invalid")
        if stop.is_set():
            raise InterruptedError("native SFTP upload stopped before creation")
        target=self.upload_target(directory,name)
        started=False
        try:
            # SFTP OPEN CREATE|EXCL is the only remote publication permitted.
            # Never use posix_rename or ordinary overwrite open.
            with self._sftp.open(target,"wx",bufsize=0) as output:
                started=True
                for offset in range(0,len(data),_CHUNK):
                    if stop.is_set():
                        raise InterruptedError("native SFTP upload stopped")
                    output.write(data[offset:offset+_CHUNK])
                output.flush()
                identity=output.stat()
                if not stat.S_ISREG(identity.st_mode) or identity.st_size!=len(data):
                    raise ValueError("remote upload size unconfirmed")
            if self._path(target)!=target or stop.is_set():
                raise InterruptedError("remote upload scope changed")
            before=self._sftp.lstat(target)
            if not stat.S_ISREG(before.st_mode) or before.st_size!=len(data):
                raise ValueError("uploaded remote object differs")
            hash_result=sha256();read=0
            with self._sftp.open(target,"rb") as result:
                if self._version(result.stat())!=self._version(before):
                    raise ValueError("uploaded remote file changed")
                while read<len(data):
                    if stop.is_set():
                        raise InterruptedError("remote upload verification stopped")
                    chunk=result.read(min(_CHUNK,len(data)-read))
                    if type(chunk) is not bytes or not chunk or len(chunk)>len(data)-read:
                        raise ValueError("remote upload verification incomplete")
                    read+=len(chunk);hash_result.update(chunk)
                if result.read(1) or self._version(result.stat())!=self._version(before):
                    raise ValueError("remote upload verification changed")
            if (self._path(target)!=target or self._version(self._sftp.lstat(target))!=self._version(before)
                    or hash_result.hexdigest()!=expected_digest or stop.is_set()):
                raise ValueError("remote upload readback digest differs")
            return {"status":"uploaded","remote_path":target,"size":len(data),"sha256":expected_digest}
        except BaseException as exc:
            if started:
                raise NativeSftpUploadUnconfirmed("new remote upload or verification remains unconfirmed") from None
            if isinstance(exc,OSError) and exc.errno==errno.EEXIST:
                raise FileExistsError("remote upload destination already exists") from None
            # A connection can fail after server-side creation but before
            # returning its handle. Never claim nothing was written.
            raise NativeSftpUploadUnconfirmed("remote exclusive creation acknowledgement unconfirmed") from None
