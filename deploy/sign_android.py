"""Prepare private release signing and preserve the installed debug-key lineage."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess


class SigningError(RuntimeError):
    pass


def private_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SigningError("Signing files must be owner-only regular files")


def run(command, environment):
    try:
        return subprocess.run(command, env=environment, check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        raise SigningError("Signing tool failed; no password or tool output will be printed") from error


def signer(key, alias, password):
    return ["--ks", str(key), "--ks-key-alias", alias, "--ks-pass", "env:" + password,
            "--key-pass", "env:" + password]


def certificate_digest(key, alias, variable, keytool, environment):
    return hashlib.sha256(run([keytool, "-exportcert", "-keystore", str(key), "-alias", alias,
                               "-storepass:env", variable], environment)).hexdigest()


def check_old_signer(old_key, installed_apk, keytool, apksigner):
    private_file(old_key)
    environment = dict(os.environ, MINDVOID_OLD_PASSWORD="android")
    old = certificate_digest(old_key, "androiddebugkey", "MINDVOID_OLD_PASSWORD", keytool, environment)
    verification = run([apksigner, "verify", "--print-certs", str(installed_apk)], environment).decode()
    actual = re.search(r"certificate SHA-256 digest:\s*([0-9a-f]+)", verification)
    if actual is None or actual.group(1) != old:
        raise SigningError("Old keystore does not match the installed APK; no signing identity will be changed")
    return old


def rotate(directory, old_key, keytool, apksigner, installed_apk):
    old = check_old_signer(old_key, installed_apk, keytool, apksigner)
    for path in (directory / "password", directory / "production.p12"):
        private_file(path)
    environment = dict(os.environ, MINDVOID_SIGN_PASSWORD=(directory / "password").read_text().strip(),
                       MINDVOID_OLD_PASSWORD="android")
    key, lineage = directory / "production.p12", directory / "lineage"
    temporary = directory / "lineage.new"
    run([apksigner, "rotate", "--out", str(temporary), "--old-signer",
         *signer(old_key, "androiddebugkey", "MINDVOID_OLD_PASSWORD"), "--new-signer",
         *signer(key, "mindvoid", "MINDVOID_SIGN_PASSWORD")], environment)
    temporary.chmod(0o600)
    os.replace(temporary, lineage)
    fingerprints = {"old": old, "production": certificate_digest(
        key, "mindvoid", "MINDVOID_SIGN_PASSWORD", keytool, environment)}
    info = directory / "signing-info.json"
    info.write_text(json.dumps({"certificate_sha256": fingerprints, "rotation_min_sdk": 33}, indent=2) + "\n")
    info.chmod(0o600)


def prepare(directory, old_key, keytool, apksigner, installed_apk):
    check_old_signer(old_key, installed_apk, keytool, apksigner)
    if directory.exists():
        raise SigningError("Signing directory already exists; reuse it for signing, never regenerate its identity")
    directory.mkdir(parents=True, mode=0o700)
    password = directory / "password"
    password.write_text(secrets.token_urlsafe(48) + "\n")
    password.chmod(0o600)
    environment = dict(os.environ, MINDVOID_SIGN_PASSWORD=password.read_text().strip(),
                       MINDVOID_OLD_PASSWORD="android")
    key = directory / "production.p12"
    run([keytool, "-genkeypair", "-alias", "mindvoid", "-keyalg", "RSA", "-keysize", "3072",
         "-validity", "10000", "-storetype", "PKCS12", "-keystore", str(key),
         "-storepass:env", "MINDVOID_SIGN_PASSWORD", "-keypass:env", "MINDVOID_SIGN_PASSWORD",
         "-dname", "CN=MindVoid Release"], environment)
    key.chmod(0o600)
    rotate(directory, old_key, keytool, apksigner, installed_apk)


def sign(directory, old_key, apk, output, apksigner):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SigningError("Signing directory must be private and not a symbolic link")
    for path in (old_key, directory / "password", directory / "production.p12",
                 directory / "lineage", directory / "signing-info.json"):
        private_file(path)
    if output.exists():
        raise SigningError("Refusing to overwrite an existing signed APK")
    environment = dict(os.environ, MINDVOID_SIGN_PASSWORD=(directory / "password").read_text().strip(),
                       MINDVOID_OLD_PASSWORD="android")
    run([apksigner, "sign", "--out", str(output), "--lineage", str(directory / "lineage"),
         "--rotation-min-sdk-version", "33", "--v4-signing-enabled", "false",
         *signer(old_key, "androiddebugkey", "MINDVOID_OLD_PASSWORD"), "--next-signer",
         *signer(directory / "production.p12", "mindvoid", "MINDVOID_SIGN_PASSWORD"), str(apk)], environment)
    fingerprints = json.loads((directory / "signing-info.json").read_text())["certificate_sha256"]
    for sdk, name in ((26, "old"), (37, "production")):
        verification = run([apksigner, "verify", "--min-sdk-version", str(sdk), "--max-sdk-version", str(sdk),
                            "--print-certs", str(output)], environment).decode()
        label = r"Signer #1" if sdk == 26 else r"Signer \(minSdkVersion=33, maxSdkVersion=\d+\)"
        actual = re.search(label + r" certificate SHA-256 digest:\s*([0-9a-f]+)", verification)
        if actual is None or actual.group(1) != fingerprints[name]:
            raise SigningError("APK signing lineage did not verify for its expected platform")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "rotate", "sign"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--old-key", type=Path, required=True)
    parser.add_argument("--keytool", default="keytool")
    parser.add_argument("--apksigner", default="apksigner")
    parser.add_argument("--apk", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--installed-apk", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.operation in ("prepare", "rotate"):
            if args.installed_apk is None:
                parser.error("prepare/rotate require --installed-apk to verify the old signing identity")
            operation = prepare if args.operation == "prepare" else rotate
            operation(args.directory, args.old_key, args.keytool, args.apksigner, args.installed_apk)
        else:
            if args.apk is None or args.output is None:
                parser.error("sign requires --apk and --output")
            sign(args.directory, args.old_key, args.apk, args.output, args.apksigner)
    except (SigningError, OSError, ValueError, KeyError) as error:
        raise SystemExit(str(error)) from None
    print("Private key and compatible lineage prepared; phone not changed" if args.operation != "sign"
          else "Release APK verified with old/new platform certificates; phone not changed")


if __name__ == "__main__":
    main()
