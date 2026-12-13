"""Pack the Amani tafsir JSON files into one encrypted file for the public repository.

    python tools/pack_amani.py <plain_dir> [key_file]

Reads every *.json file in <plain_dir> (made by the conversion tools), puts them in a
compressed zip and encrypts it with Fernet (AES-128-CBC + HMAC-SHA256) into
data/amani.enc. The key is read from [key_file] (default: AMANI_KEY env var); if the
key file does not exist, a new key is generated and written there.

The key must never be committed: give it to the bot as the AMANI_KEY environment
variable (on Railway: Variables).
"""
import io
import os
import sys
import zipfile

from cryptography.fernet import Fernet

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "data", "amani.enc")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    plain_dir = sys.argv[1]
    key_file = sys.argv[2] if len(sys.argv) > 2 else None

    key = os.environ.get("AMANI_KEY", "").strip().encode()
    if key_file:
        if os.path.exists(key_file):
            with open(key_file, "rb") as f:
                key = f.read().strip()
        else:
            key = Fernet.generate_key()
            with open(key_file, "wb") as f:
                f.write(key)
            print(f"new key written to {key_file}")
    if not key:
        sys.exit("no key: pass a key file or set AMANI_KEY")

    names = sorted(n for n in os.listdir(plain_dir) if n.endswith(".json"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n in names:
            z.write(os.path.join(plain_dir, n), n)
    token = Fernet(key).encrypt(buf.getvalue())
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "wb") as f:
        f.write(token)
    print(f"{len(names)} files -> {OUT} ({len(token) // 1024} KB)")


if __name__ == "__main__":
    main()
