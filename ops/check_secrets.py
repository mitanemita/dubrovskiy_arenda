"""No token or path output. Scan the checkout and every object newly introduced on this branch."""
import re
import subprocess
import sys

PATTERN = re.compile(
    rb"\d{7,12}:[A-Za-z0-9_-]{33,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|-----BEGIN [ A-Z]*PRIVATE KEY-----"
    rb"|sk-[a-zA-Z0-9_-]{30,}|(?i:(?:BOT_TOKEN|SECRET_KEY)\s*=\s*['\"][^'\"\n]{8,})"
)
PRIVATE = re.compile(rb"(?i)(?:^|/)(?:\.env(?!\.example$)(?:\..*)?|id_rsa|id_ed25519)$|\.(?:pdf|xlsx?|docx?|dump|backup|sql(?:\.gz)?|sqlite3?|db|pem|key|p12|pfx|csv|pyc|zip)$")


def git(*args):
    return subprocess.check_output(["git", *args])


def scan(base):
    objects = set()
    blocked = 0
    for line in git("ls-tree", "-rz", "HEAD").split(b"\0"):
        if line:
            meta, path = line.split(b"\t", 1)
            blocked += bool(PRIVATE.search(path))
            objects.add(meta.split()[-1])
    args = ["--all"] if base == "all" else [base + "..HEAD"]
    for line in git("rev-list", "--objects", *args).splitlines():
        oid, _, path = line.partition(b" ")
        objects.add(oid)
        blocked += bool(PRIVATE.search(path))
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        for oid in objects:
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            _, kind, size = proc.stdout.readline().split()
            data = proc.stdout.read(int(size))
            proc.stdout.read(1)
            if kind != b"tree" and PATTERN.search(data):
                blocked += 1
    print(f"objects={len(objects)} findings={blocked}")
    return bool(blocked)


if __name__ == "__main__":
    sys.exit(scan(sys.argv[1] if len(sys.argv) > 1 else "all"))
