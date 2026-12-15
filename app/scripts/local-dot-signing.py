#!/usr/bin/env python3
"""Create a Freefall-only local codesign identity; never change certificate trust."""
import fcntl
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import tempfile

SECURITY = "/usr/bin/security"
OPENSSL = "/usr/bin/openssl"
NAME = "Freefall Local Signing"
HOME = Path.home()
KEYCHAIN = HOME / "Library/Keychains/freefall-dot-signing.keychain-db"
PRIVATE = HOME / "Library/Application Support/Freefall/Signing"
PASSFILE = PRIVATE / "keychain.pass"

def run(argv, **kw):
    return subprocess.run(argv, check=True, text=True, capture_output=True, **kw).stdout

def security_private(*args):
    # security's interactive command parser reads credentials from this pipe,
    # not argv. Its diagnostic output is deliberately never relayed.
    if any(any(c in a for c in '\n\r\0') for a in args):
        raise RuntimeError("Unsupported keychain path")
    cmd = " ".join('"' + a.replace('\\', '\\\\').replace('"', '\\"') + '"' for a in args)
    result = subprocess.run([SECURITY, "-i"], input=cmd+"\n",
                            text=True, capture_output=True)
    if result.returncode or re.search(r"returned\s+[1-9]|\bsecurity:", result.stderr, re.I):
        raise RuntimeError(f"security {args[0]} failed")

def keychains():
    return shlex.split(run([SECURITY, "list-keychains", "-d", "user"]))

def identity():
    out = run([SECURITY, "find-certificate", "-c", NAME, "-Z", str(KEYCHAIN)])
    hashes = re.findall(r"(?im)^SHA-1 hash: ([0-9a-f]{40})$", out)
    if len(set(hashes)) != 1:
        raise RuntimeError("Could not identify the unique Freefall certificate")
    return hashes[0].upper()

def verify_private(path):
    st = path.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RuntimeError("Signing path is not private to the current user")


def setup():
    if KEYCHAIN.is_symlink() or PRIVATE.is_symlink() or PASSFILE.is_symlink():
        raise RuntimeError("Refusing a symlink in the signing paths")
    if KEYCHAIN.exists() or PASSFILE.exists():
        if not KEYCHAIN.is_file() or not PASSFILE.is_file():
            raise RuntimeError("Existing signing files must be reviewed; nothing replaced")
        verify_private(KEYCHAIN)
        verify_private(PASSFILE)
        password = PASSFILE.read_text().strip()
        if not re.fullmatch(r"[a-f0-9]{48}", password):
            raise RuntimeError("Unexpected signing password format")
        security_private("unlock-keychain", "-p", password, str(KEYCHAIN))
        print(identity())
        return
    saved = keychains()
    try:
        with tempfile.TemporaryDirectory(prefix="freefall-codesign.") as folder:
            wd = Path(folder)
            cfg = wd / "leaf.cnf"
            cfg.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                           f"[dn]\nCN={NAME}\n"
                           "[ext]\nbasicConstraints=critical,CA:false\n"
                           "keyUsage=critical,digitalSignature\nextendedKeyUsage=critical,codeSigning\n")
            key, cert, box = (str(wd / i) for i in ("key.pem", "cert.pem", "id.p12"))
            run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                 "-config", str(cfg), "-keyout", key, "-out", cert])
            wrap_pass = secrets.token_hex(24)
            run([OPENSSL, "pkcs12", "-export", "-inkey", key, "-in", cert, "-name", NAME,
                 "-out", box, "-passout", "stdin"], input=wrap_pass+"\n")
            password = secrets.token_hex(24)
            # Write only if absent. If a later step fails, preserve files for
            # inspection rather than destroying or overwriting signing keys.
            with PASSFILE.open("x") as credential:
                credential.write(password+"\n")
            security_private("create-keychain", "-p", password, str(KEYCHAIN))
            if not KEYCHAIN.is_file():
                raise RuntimeError("Dedicated keychain was not created")
            verify_private(KEYCHAIN)
            security_private("unlock-keychain", "-p", password, str(KEYCHAIN))
            security_private("import", box, "-k", str(KEYCHAIN), "-P", wrap_pass, "-T", "/usr/bin/codesign")
            security_private("set-key-partition-list", "-S", "apple-tool:,apple:", "-s", "-k", password, str(KEYCHAIN))
            print(identity())
    finally:
        current = keychains()
        own = str(KEYCHAIN)
        if own not in saved and own in current:
            run([SECURITY, "list-keychains", "-d", "user", "-s",
                 *[path for path in current if path != own]])


def main():
    os.umask(0o077)
    if PRIVATE.is_symlink():
        raise RuntimeError("Refusing a symlink in the signing paths")
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    verify_private(PRIVATE)
    lock = os.open(PRIVATE / "setup.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        st = os.fstat(lock)
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise RuntimeError("Signing lock is not private")
        fcntl.flock(lock, fcntl.LOCK_EX)
        setup()
    finally:
        os.close(lock)

if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as e:
        # Failed subprocess arguments/output could contain secrets; never print them.
        print(str(e) if isinstance(e, RuntimeError) else f"Signing setup failed ({type(e).__name__})", file=sys.stderr)
        sys.exit(1)
