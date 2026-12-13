"""Exact bundled ADB identity, exclusively for the no-session macOS reader."""
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import stat
import subprocess

from .guest_baseline import GuestBaselineError

# Derived from the digest-verified upstream arm64 3.3.3 DMG, not PATH.
CONTENTS=Path('/Applications/QtScrcpy.app/Contents')
MEMBERS={
    'Info.plist':'7bb49fe83680592cfe2230a24d415aa1df21d5ba8ec0c04e8c1d7a819172da46',
    'MacOS/QtScrcpy':'34e51372c7b0dc9342433c1f8fe0c0924212c25623ee55b210fdddfb43d97072',
    'MacOS/adb':'1f026d5b3eed76725038f1a12bf78503fe871cf73b3d26502f83595056cd243c',
}

def stamp(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_mode


@contextmanager
def official_qt_adb():
    with ExitStack() as stack:
        files={}
        def stable():
            for path,(f,before) in files.items():
                if (path.resolve(strict=True)!=path or stamp(path.stat())!=before
                        or stamp(os.fstat(f.fileno()))!=before):
                    raise GuestBaselineError('guest_qt_image_changed')
        for member,expected in MEMBERS.items():
            path=CONTENTS/member
            if path.resolve(strict=True)!=path:
                raise GuestBaselineError('guest_qt_release_path')
            f=stack.enter_context(os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb'))
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise GuestBaselineError('guest_qt_release_member')
            files[path]=(f,stamp(st))
            if hashlib.file_digest(f,'sha256').hexdigest()!=expected:
                raise GuestBaselineError('guest_qt_release_member')
        adb=CONTENTS/'MacOS/adb'
        stable()
        result=subprocess.run(['/usr/bin/codesign','--verify','--strict','--all-architectures',
            '-R=anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV" and identifier "adb"',
            str(adb)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        if result.returncode:
            raise GuestBaselineError('guest_qt_adb_signature')
        stable()
        yield files[adb][0],stable
